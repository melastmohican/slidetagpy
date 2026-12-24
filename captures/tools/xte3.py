import pickle
out=pickle.load(open('att.pkl','rb'))
t0=out[0][0]
pk=[]; buf=b''; pend=0
for ts,s,h,b in out:
    if b[0] not in (0x52,0x1b): continue
    v=b[3:]
    if s:
        if pend>0:
            buf+=v; pend-=len(v)
            if pend<=0: pk.append((ts,'TX',buf)); buf=b''; pend=0
            continue
        if v[:3]!=b'XTE': continue
        if v[3]==2:
            ln=int.from_bytes(v[4:6],'big'); buf=v; pend=ln-len(v)
            if pend<=0: pk.append((ts,'TX',buf)); buf=b''; pend=0
        else: pk.append((ts,'TX',v))
    else:
        if v[:3]==b'XTE': pk.append((ts,'RX',v))
# summarize: collapse runs of page packets
i=0; sess=0
while i<len(pk):
    ts,d,p=pk[i]; t=(ts-t0)/1e6
    if d=='TX' and p[3]==2:
        j=i; tot=p[7]; first=p[8:9]
        while j<len(pk) and pk[j][1]=='TX' and pk[j][2][3]==2: j+=1
        print('%9.2f   PAGES x%d (total=%d) %.1fs'%(t,j-i,tot,(pk[j-1][0]-ts)/1e6)); i=j; continue
    if d=='TX': print('%9.2f TX cmd=%02x len=%d params=%s'%(t,p[6],p[4],p[7:].hex()))
    else: print('%9.2f   RX %s'%(t,p[6:].hex()))
    i+=1
pickle.dump(pk,open('pk2.pkl','wb'))
