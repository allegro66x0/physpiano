import numpy as np, piano
from piano import FS, NoteParams
from analyze import band_db
def meas(f0, **kw):
    out=[]
    for vel in (0.8,2.5,5.0):
        p=NoteParams(f0, **kw)
        x,p,sc,hf=piano.render_note(f0,vel,0.6,params=p,return_info=True)[:4]
        on=np.nonzero(hf>0)[0]; _,c=band_db(np.asarray(x),0.005,0.5)
        out.append(f"v{vel}: ct={on.max()/FS*1e3:.2f} c/f0={c/f0:.2f}")
    return " | ".join(out)
for f0 in (110, 261.63, 440, 1046.5, 2093):
    for xh in (0.125, 0.11, 0.1, 0.09, 0.075, 0.06):
        print(f"{f0:7.1f} xh={xh:.3f} ::", meas(f0, x_hammer=xh))
