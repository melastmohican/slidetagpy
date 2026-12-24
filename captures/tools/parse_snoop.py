import struct, sys, collections
d = open(sys.argv[1],'rb').read()
assert d[:8]==b'btsnoop\0'
ver, dl = struct.unpack('>II', d[8:16]); print('ver',ver,'datalink',dl)
off=16; recs=[]
while off+24<=len(d):
    ol, il, fl, dr, ts = struct.unpack('>IIIIq', d[off:off+24]); off+=24
    recs.append((ts, fl, d[off:off+il])); off+=il
print('records', len(recs))
# reassemble ACL
pend={}
out=[]
t0=None
for ts,fl,p in recs:
    if dl==1002:
        if not p or p[0]!=2: continue
        p=p[1:]
    sent = (fl&1)==0   # 0 = sent (host->controller)
    h,l = struct.unpack('<HH', p[:4]); handle=h&0xfff; pb=(h>>12)&3
    pay=p[4:4+l]
    key=(handle,sent)
    if pb in (0,2):
        if len(pay)<4: continue
        ll,cid = struct.unpack('<HH', pay[:4]); pend[key]=[ll,cid,pay[4:]]
    elif pb==1 and key in pend:
        pend[key][2]+=pay
    else: continue
    ll,cid,buf = pend[key]
    if len(buf)>=ll:
        if cid==4: out.append((ts,sent,handle,buf[:ll]))
        del pend[key]
print('ATT pdus', len(out))
cnt=collections.Counter((s,b[0]) for _,s,_,b in out)
for k,v in sorted(cnt.items()): print('dir', 'TX' if k[0] else 'RX', 'op 0x%02x'%k[1], v)
open('att.txt','w').write('')
import pickle; pickle.dump(out, open('att.pkl','wb'))
t0=out[0][0] if out else 0
with open('att.txt','w') as f:
    for ts,s,h,b in out:
        f.write('%9.3f %s h=%03x op=%02x %s\n'%((ts-t0)/1e6,'TX' if s else 'RX',h,b[0],b[1:].hex()))
