#!/usr/bin/env python3
"""Register the running FilmEditor with an external Claude Code client over MCP.

The embedded chat already launches its own pinned FilmEditor MCP server; this is
only for using FilmEditor's tools from a separate Claude Code session.
"""
import argparse
from pathlib import Path
import os
import shutil
import subprocess
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from film.core import claude_cli

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--workspace',default=str(Path.home()/'Movies/FilmEditor'))
    p.add_argument('--scope',choices=('user','local','project'),default='user',help='Claude Code MCP scope (default: user)')
    a=p.parse_args(); claude=os.environ.get('FILM_CLAUDE') or shutil.which('claude') or claude_cli()
    if claude and not os.access(claude,os.X_OK): raise SystemExit('FILM_CLAUDE is not executable')
    if not claude: raise SystemExit('Install Claude Code and sign in with claude auth login first')
    old=subprocess.run([claude,'mcp','get','filmeditor'],capture_output=True,text=True)
    if old.returncode==0:
        print(old.stdout); raise SystemExit('Entry already exists; check its workspace. Nothing was replaced.')
    subprocess.run([claude,'mcp','add','--scope',a.scope,'filmeditor','--',sys.executable,'-B',str(ROOT/'app.py'),'mcp',
                    '--workspace',str(Path(a.workspace).expanduser().resolve())],check=True)
    print('Registered. Start FilmEditor, then call film_assets from Claude Code after selecting a project.')
if __name__=='__main__': main()
