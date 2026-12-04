import numpy as np, piano
from piano import FS, NoteParams
from analyze import band_db
def meas(f0, **kw):
    out=[]
    for vel in (0.8,2.5,5.0):
        p=NoteParams(f0, **kw)
        x,p,sc,hf=piano.render_note(f0,vel,0.6,params=p,return_info=True)[:4]
        on=np.nonzero(hf>0)[0]; _,c=band_db(np.asarray(x),0.005,0.5)
        out.append(f"v{vel}: ct={on.max()/FS*1e3:.2f} c/f0={c/f0:.2f} F={hf.max():.0f}")
    return " | ".join(out)
for f0 in (110,261.63,1046.5):
  for F1 in (15,30,60):
    for a in (2.5,3.0,3.5):
        print(f"{f0:6.0f} F1={F1:3d} a={a} ::", meas(f0,K_H=F1/(1e-3)**a,alpha_H=a))
