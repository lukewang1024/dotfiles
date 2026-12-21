"""Entry point retained for existing Termux:Widget shortcuts."""

from pathlib import Path
import runpy

if __name__ == '__main__':
    runpy.run_path(str(Path(__file__).resolve().parents[1] / 'shell' / 'pwa-tunnel.py'),
                   init_globals={'TERMUX_WIDGET': True}, run_name='__main__')
