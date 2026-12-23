#!/usr/bin/env python3
"""Add or remove a customer's locked photo album.

  pip install pillow cryptography mozjpeg-lossless-optimization
  python3 tools/customers.py add  "/path/to/photos" --code CODE --title "Night Out" --place "Boston, Massachusetts"
  python3 tools/customers.py add  "/path/to/photos" --code CODE --title "Club Night" --store ../customers-2 --hours --as-is
  python3 tools/customers.py remove --code CODE [--store ../customers-2]

GitHub gives each project about 1 GB. A big album can keep its photos in a second Pages project (--store: a clone
of it, next to this one); its lock file always stays here, so every code works on the one Customers page.

Then commit and push. Photos are encrypted before they are written; never commit originals or codes.
Codes are letters and numbers; capitals, spaces and dashes are ignored.
"""
import argparse,base64,datetime,glob,hashlib,io,json,os,re,secrets,zlib
from concurrent.futures import ProcessPoolExecutor
from PIL import Image,ImageOps
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SALT,ROUNDS=b'maxlusser/customers/v1',1000000   # must match index.html

def seal(key,data):
    iv=secrets.token_bytes(12);return iv+AESGCM(key).encrypt(iv,data,None)
def lock(code):
    code=re.sub('[^A-Z0-9]','',code.upper());assert code,'The code needs letters or numbers'
    r=hashlib.pbkdf2_hmac('sha256',code.encode(),SALT,ROUNDS);h=lambda i:HKDF(hashes.SHA256(),32,None,i).derive(r)
    return os.path.join(ROOT,'a',h(b'id')[:16].hex()),h(b'key')
STORE=ROOT
def put(key,data,store=None):
    n=secrets.token_hex(8);open(os.path.join(store or STORE,'v',n),'wb').write(seal(key,data));return n
def webp(im,size,q):
    im=im.copy();im.thumbnail((size,size),Image.LANCZOS);o=io.BytesIO();im.save(o,'WEBP',quality=q,method=4);return o.getvalue()
def photo(job):
    import mozjpeg_lossless_optimization as moz
    path,key,store,asis=job;raw=open(path,'rb').read();out=raw if asis else moz.optimize(raw,copy=moz.COPY_MARKERS.ALL)
    a,b=Image.open(io.BytesIO(raw)),Image.open(io.BytesIO(out))
    if not asis and (len(out)>=len(raw) or a.tobytes()!=b.tobytes()):out=raw   # same pixels or nothing
    im=Image.open(io.BytesIO(out));taken=im.getexif().get_ifd(0x8769).get(36867) or datetime.datetime.fromtimestamp(os.path.getmtime(path)).strftime('%Y:%m:%d %H:%M:%S')
    im=ImageOps.exif_transpose(im).convert('RGB');w,h=im.size;im.thumbnail((2000,2000),Image.LANCZOS)
    c='#%02x%02x%02x'%im.resize((1,1),Image.BOX).getpixel((0,0))
    return dict(n=os.path.basename(path),d=taken,w=w,h=h,c=c,s=len(out),z=zlib.crc32(out),f=put(key,out,store),t=put(key,webp(im,800,72),store),v=put(key,webp(im,1800,78),store))
def night(p):   # shots before 6 am belong to the night before
    return (datetime.datetime.strptime(p['d'][:19],'%Y:%m:%d %H:%M:%S')-datetime.timedelta(hours=6)).date()
def add(a):
    path,key=lock(a.code)
    if os.path.exists(path):raise SystemExit('That code is already in use.')
    files=sorted(f for f in glob.glob(os.path.join(a.folder,'*')) if f.lower().endswith(('.jpg','.jpeg')))
    if not files:raise SystemExit('No JPEG photos in that folder.')
    master=secrets.token_bytes(32);store=os.path.abspath(a.store) if a.store else ROOT;os.makedirs(os.path.join(store,'v'),exist_ok=True)
    with ProcessPoolExecutor() as ex:P=list(ex.map(photo,[(f,master,store,a.as_is) for f in files]))
    P.sort(key=lambda p:(p['d'],p['n']));N=[]
    for i,p in enumerate(P):
        d=night(p);h=int(p['d'][11:13])
        if a.hours:
            k=f'{d}-{h}';lab='Midnight' if h==0 else f'{h%12 or 12} {"AM" if h<12 else "PM"}'
            if not N or N[-1]['id']!='h'+k:N.append(dict(id='h'+k,name=lab,short=lab,a=i,b=i))
            N[-1]['b']=i+1;continue
        if not N or N[-1]['id']!='n'+d.isoformat():N.append(dict(id='n'+d.isoformat(),name=f'{d:%B} {d.day}',short=f'{d:%b} {d.day}',a=i,b=i))
        N[-1]['b']=i+1
    pick=[int(x)-1 for x in a.pick.split(',')] if a.pick else sorted({round(k*(len(P)-1)/4) for k in range(5)})
    names=list(dict.fromkeys(f'{night(p):%B} {night(p).day}' for p in P));when=(' and '.join(names) if len(names)<3 else names[0]+' to '+names[-1])+f', {night(P[-1]).year}'
    M=dict(title=a.title,brief=[a.title]+([a.by] if a.by else [])+[a.place,when],pick=pick,nights=N,photos=P,key=base64.b64encode(master).decode())
    if store!=ROOT:M['base']='/'+os.path.basename(store)+'/'
    if a.reduced:M['reduced']=1
    open(path,'wb').write(seal(key,json.dumps(M).encode()));print(f'Added {len(P)} photos, {sum(p["s"] for p in P)/1e6:.0f} MB');space(store)
def remove(a):
    path,key=lock(a.code)
    if not os.path.exists(path):raise SystemExit('No album has that code.')
    b=open(path,'rb').read();M=json.loads(AESGCM(key).decrypt(b[:12],b[12:],None));store=os.path.abspath(a.store) if a.store else ROOT
    if M.get('base') and store==ROOT:raise SystemExit('This album keeps its photos in '+M['base']+'. Pass --store with a clone of it.')
    for p in M['photos']:
        for k in 'ftv':
            f=os.path.join(store,'v',p[k]);os.path.exists(f) and os.remove(f)
    os.remove(path);print('Removed',M['title']);space(store)
def space(root):
    t=sum(os.path.getsize(os.path.join(r,f)) for r,d,fs in os.walk(root) if '.git' not in r.split(os.sep) for f in fs)
    print(f'Site is now {t/1e6:.0f} MB. GitHub allows about 1000 MB.')
if __name__=='__main__':
    ap=argparse.ArgumentParser();sp=ap.add_subparsers(dest='cmd',required=True)
    x=sp.add_parser('add');x.add_argument('folder');x.add_argument('--code',required=True);x.add_argument('--title',required=True);x.add_argument('--place',default='Boston, Massachusetts');x.add_argument('--pick',help='photo numbers for the opening, like 3,8,12,20,31 (last one lands on top)')
    x.add_argument('--by',help='DJ or artist, shown in the opening');x.add_argument('--store');x.add_argument('--hours',action='store_true',help='one section per hour instead of per night');x.add_argument('--as-is',action='store_true',help='files are already prepared: do not repack');x.add_argument('--reduced',action='store_true',help='photos are not full size: do not say they are')
    y=sp.add_parser('remove');y.add_argument('--code',required=True);y.add_argument('--store')
    a=ap.parse_args();(add if a.cmd=='add' else remove)(a)
