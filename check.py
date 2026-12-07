import time, numpy as np
from piano import render_note, NoteParams, FS
for f0 in [32.7, 110, 261.63, 440*2**(1/48), 1046.5, 3520]:
    t=time.time()
    x,p,sc,_ = render_note(f0, 2.0, 2.0, return_info=True)[:4]
    el=time.time()-t
    assert np.all(np.isfinite(x))
    seg = x[int(0.1*FS):int(1.1*FS)]*np.hanning(FS)
    X = np.abs(np.fft.rfft(seg, 16*FS)); fr=np.fft.rfftfreq(16*FS,1/FS)
    # find peak near f0 and near 2..5 f0
    pk=[]
    for n in range(1,6):
        fe=n*f0*np.sqrt(1+p.B*n*n)
        m=(fr>fe*0.97)&(fr<fe*1.03)
        if fe>FS/2 or not m.any(): break
        pk.append(fr[m][np.argmax(X[m])])
    e1=np.sqrt(np.mean(x[int(0.1*FS):int(0.2*FS)]**2)); e2=np.sqrt(np.mean(x[int(1.8*FS):int(1.9*FS)]**2))
    print(f"f0={f0:8.2f} N={sc.N:4d} os={sc.os} t={el:5.2f}s peaks={[round(a,2) for a in pk]} cents_err={1200*np.log2(pk[0]/f0):+.2f} decay_dB={20*np.log10(e2/e1):.1f}")
