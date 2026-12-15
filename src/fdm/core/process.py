"""Logged subprocess execution (never through a shell)."""
import json, subprocess

def log_command(argv,r,s,timeout):
    logs=r/'logs'; logs.mkdir(exist_ok=True)
    with (logs/(s+'.log')).open('a',encoding='utf-8') as f:
        f.write(json.dumps(argv,ensure_ascii=False)+'\n'); f.flush()
        subprocess.run(argv,cwd=r/s,stdout=f,stderr=subprocess.STDOUT,timeout=timeout,check=True,shell=False)
