import numpy as np
exec(open('decode_app.py').read().split("names=")[0])
t,f=files[-1]; print('time',t,'len',len(f))
px=decode(f)[:57600].reshape(240,240)
lut=np.array([PAL.get(v,(255,0,255)) for v in range(8)],dtype=np.uint8)
Image.fromarray(lut[px]).resize((480,480),Image.NEAREST).save('appimgs/todo_done.png')
print('colors',np.unique(px))
d=px==0
rows=np.where(d.any(axis=1))[0]
g=[];s=rows[0];p=rows[0]
for r in rows[1:]:
    if r!=p+1: g.append((s,p)); s=r
    p=r
g.append((s,p)); print('row groups',g)
