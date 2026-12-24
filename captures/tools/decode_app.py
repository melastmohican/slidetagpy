import pickle, numpy as np
from PIL import Image
pk=pickle.load(open('pk2.pkl','rb')); out=pickle.load(open('att.pkl','rb')); t0=out[0][0]
PAL={0:(35,25,40),1:(210,218,220),2:(230,220,20),3:(170,60,40),5:(70,80,160),6:(60,130,80)}
files=[]; cur={}; clr=None
for ts,d,x in pk:
    if d!='TX': continue
    if x[3]==1 and x[6]==1: clr=ts; cur={}
    elif x[3]==2:
        cur[x[8]]=x[9:]
        if len(cur)==x[7]: files.append(((clr-t0)/1e6,b''.join(cur[k] for k in sorted(cur)))); cur={}
def decode(f):
    comp=f[33]; body=f[38:38+int.from_bytes(f[34:38],'big')]
    if comp==0: nib=body
    else:
        out=bytearray(); i=0
        while i+1<len(body):
            out+=bytes([body[i+1]])*body[i]; i+=2
        nib=bytes(out)
    a=np.frombuffer(nib,dtype=np.uint8)
    px=np.empty(a.size*2,dtype=np.uint8); px[0::2]=a>>4; px[1::2]=a&15
    return px
names={3651.8:'todo',3700.1:'calendar',3756.3:'countdown',3846.8:'qr',3946.5:'badge'}
for t,f in files:
    k=min(names,key=lambda n:abs(n-t))
    if abs(k-t)>1: continue
    px=decode(f); print(names[k],len(px))
    px=np.pad(px,(0,max(0,57600-len(px))))[:57600]
    lut=np.array([PAL.get(v,(255,0,255)) for v in range(8)],dtype=np.uint8)
    Image.fromarray(lut[px].reshape(240,240,3)).resize((480,480),Image.NEAREST).save('appimgs/%s.png'%names[k])
