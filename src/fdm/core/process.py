"""Logged subprocess execution (never through a shell)."""
import subprocess
import time
from pathlib import Path
from datetime import datetime, timezone
from .artifact import safe
from .diagnostics import event, error_fields


def log_command(argv,r,s,timeout):
    output=safe(r,'logs/'+s+'.log')
    output.parent.mkdir(exist_ok=True)
    started=time.monotonic()
    event('process.started',stage=s,executable=Path(argv[0]).name,argument_count=len(argv)-1,timeout_seconds=timeout,output_log=str(output))
    try:
        with output.open('a',encoding='utf-8') as f:
            f.write(f'\n--- {datetime.now(timezone.utc).isoformat()} FDM process {Path(argv[0]).name} (timeout={timeout}s) ---\n'); f.flush()
            result=subprocess.run(argv,cwd=r/s,stdout=f,stderr=subprocess.STDOUT,timeout=timeout,check=True,shell=False)
    except Exception as exc:
        event('process.failed',level='ERROR',stage=s,duration_ms=round((time.monotonic()-started)*1000),**error_fields(exc))
        raise
    event('process.completed',stage=s,returncode=result.returncode,duration_ms=round((time.monotonic()-started)*1000))
