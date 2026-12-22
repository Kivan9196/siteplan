"""Run tests using an isolated, disposable profile. Run from source root."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def run_suite():
    # Test code can spawn Python workers, never installed desktop applications.
    import unittest
    def guard(event,args):
        if event=='subprocess.Popen':
            command=args[1]
            path=args[0]
            if not path and isinstance(command,str):
                # On Windows the explicit executable is typically None.
                import shlex
                first=shlex.split(command,posix=False)[0]
                path=first.strip('"')
            if os.path.normcase(str(path))==os.path.normcase(sys.executable):
                return
        elif event!='os.startfile':
            return
        raise AssertionError('시험 중 외부 프로그램 실행을 차단했습니다.')
    sys.addaudithook(guard)
    unittest.main(module=None,argv=['unittest','discover','-s','tests',*sys.argv[2:]])


def main():
    root=Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix='siteplan-tests-') as tmp:
        env={k:v for k,v in os.environ.items()
             if not k.upper().startswith(('JIJEOK_','SITEPLAN_','VWORLD_','PYTHONPATH'))}
        env.update(LOCALAPPDATA=tmp,JIJEOK_HOME=tmp,JIJEOK_WORK=str(Path(tmp)/'work'),
                   PYTHONDONTWRITEBYTECODE='1',PYTHONUTF8='1',PYTHONIOENCODING='utf-8')
        return subprocess.call([sys.executable,'-B','-c','import runpy,sys;sys.path.insert(0,sys.argv[1]);'+
                                "runpy.run_path('tools/check.py')['run_suite']()",str(root),*sys.argv[1:]],
                               env=env,cwd=root)


if __name__=='__main__':
    raise SystemExit(main())
