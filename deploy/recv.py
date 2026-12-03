# One-shot receiver: accept one POST (the site zip), extract, then exit.
# Never leave this running; it is not a general-purpose file server.
import io,os,zipfile
from http.server import BaseHTTPRequestHandler as B,HTTPServer as S
D=r"C:\metro-pass-planner\site"
os.makedirs(D,exist_ok=True)
class H(B):
 def do_GET(s):
  b=b"ready";s.send_response(200);s.send_header("Content-Length",str(len(b)));s.end_headers();s.wfile.write(b)
 def do_POST(s):
  d=s.rfile.read(int(s.headers.get("Content-Length","0")));n=[]
  try:
   with zipfile.ZipFile(io.BytesIO(d)) as z:
    for f in z.namelist():
     if ".." in f or f.endswith("/"):continue
     k=os.path.basename(f);open(os.path.join(D,k),"wb").write(z.read(f));n.append(k)
   m="OK %d %s"%(len(d),",".join(n))
  except Exception as e:m="ERR %s"%e
  b=m.encode();s.send_response(200);s.send_header("Content-Length",str(len(b)));s.end_headers();s.wfile.write(b)
 def log_message(s,*a):pass
S(("0.0.0.0",80),H).handle_request()
