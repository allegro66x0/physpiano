import sys, numpy as np, piano
from piano import FS, NoteParams
from analyze import band_db
def meas(f0, **kw):
    out=[]
    for vel in (0.8,2.5,5.0):
        p=NoteParams(f0, **kw)
        if 'F1' in kw: pass
        x,p,sc,hf=piano.render_note(f0,vel,0.6,params=p,return_info=True)[:4]
        on=np.nonzero(hf>0)[0]; _,c=band_db(np.asarray(x),0.005,0.5)
        out.append(f"v{vel}: ct={on.max()/FS*1e3:.2f} c/f0={c/f0:.2f} F={hf.max():.0f}")
    return " | ".join(out)
for f0,base in [(261.63,(140,2.5,2.9e-3)),(440,(180,2.61,2.7e-3)),(1046.5,(350,2.8,2.3e-3))]:
    for F1,a,M in [base,(base[0]*2,base[1],base[2]),(base[0]*2,base[1]+0.4,base[2]),(base[0]*4,base[1]+0.4,base[2]),(base[0]*2,base[1]+0.4,base[2]*0.7)]:
        K=F1/(1e-3)**a
        print(f"{f0:7.1f} F1={F1:5.0f} a={a:.2f} M={M*1e3:.1f}g ::", meas(f0,K_H=K,alpha_H=a,M_H=M))
