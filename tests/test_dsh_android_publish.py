import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.environ.get('TERMUX_VERSION') and shutil.which('node') and shutil.which('clang'),
                     'requires Termux, Node and clang')
class DshAndroidPublishTest(unittest.TestCase):
    def test_atomic_publication_rejects_collisions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            addon = root / 'publish.node'
            subprocess.run(['clang', '-shared', '-fPIC', '-DNAPI_VERSION=8',
                            '-I' + os.environ['PREFIX'] + '/include/node',
                            '-o', str(addon), str(ROOT / 'util/agent/dsh-android-publish.c')],
                           check=True, capture_output=True)
            code = r'''
                const fs = require('fs'), path = require('path');
                const addon = require(process.argv[1]), root = process.argv[2];
                const source = path.join(root, 'source'), target = path.join(root, 'target');
                fs.writeFileSync(source, 'new'); fs.writeFileSync(target, 'original');
                if (addon.publish(source, target) !== 17 || fs.readFileSync(target, 'utf8') !== 'original'
                    || !fs.existsSync(source)) throw Error('collision handling failed');
                fs.unlinkSync(target);
                if (addon.publish(source, target) !== 0 || fs.existsSync(source)
                    || fs.readFileSync(target, 'utf8') !== 'new') throw Error('publication failed');
            '''
            subprocess.run(['node', '-e', code, str(addon), str(root)], check=True, capture_output=True)
