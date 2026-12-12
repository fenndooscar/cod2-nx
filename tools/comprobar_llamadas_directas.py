# cod2 - direct-call normalization must retain hooks added after an earlier optimization pass.
# Run: python tools/comprobar_llamadas_directas.py
import pathlib
import subprocess
import sys
import tempfile

repo = pathlib.Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory(prefix='cod2_calls_') as folder:
    root = pathlib.Path(folder)
    source = root / 'cod2_recomp.0.cpp'
    hooks = root / 'hooks.txt'
    source.write_text('sub_82090000(ctx, base);\n__imp__sub_82090004(ctx, base);\n', encoding='utf-8')
    hooks.write_text('sub_82090004\n', encoding='utf-8')
    command = [sys.executable, str(repo / 'tools/llamadas_directas.py'), '--gen', folder,
               '--enganchadas', str(hooks)]
    subprocess.run(command, check=True)
    expected = '__imp__sub_82090000(ctx, base);\nsub_82090004(ctx, base);\n'
    assert source.read_text() == expected
    subprocess.run(command, check=True)
    assert source.read_text() == expected
    subprocess.run(command + ['--deshacer'], check=True)
    assert '__imp__' not in source.read_text()
print('new hook repairs old direct call; normalization is idempotent and reversible: ok')
