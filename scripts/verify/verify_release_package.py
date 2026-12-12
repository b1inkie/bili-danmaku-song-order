"""检查待发布签名包与构建EXE一致，安装白名单无个人数据。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _bootstrap import setup
ROOT, OUTPUT = setup()
import argparse
import json
import tempfile
import zipfile
from core.update_protocol import FILES, digest, parse_manifest, unpack_package
from core.version import APP_NAME, EXE_NAME, VERSION


def verify(directory, exe):
    manifest = parse_manifest((directory / 'latest.json').read_bytes(),
                              (directory / 'latest.json.sig').read_bytes())
    assert manifest['version'] == VERSION, manifest['version']
    package = directory / f'{APP_NAME}-v{VERSION}-win-x64.zip'
    assert manifest['url'].endswith('/' + package.name)
    assert manifest['exeSha256'] == digest(exe), 'signed manifest refers to a different EXE'
    with zipfile.ZipFile(package) as archive:
        expected = {APP_NAME + '/' + name for name in FILES}
        assert set(archive.namelist()) == expected, archive.namelist()
        assert len(archive.namelist()) == len(expected)
    with tempfile.TemporaryDirectory(prefix='songdesk-release-check-') as temporary:
        unpack_package(package, Path(temporary) / 'unpacked', manifest)
    sums = (directory / 'SHA256SUMS.txt').read_text('ascii').splitlines()
    assert sums == [manifest['sha256'] + '  ' + package.name,
                    manifest['exeSha256'] + '  ' + EXE_NAME]
    report = {'version': VERSION, 'signatureVerified': True, 'package': str(package.resolve()),
              'size': package.stat().st_size, 'sha256': manifest['sha256'],
              'exeSha256': manifest['exeSha256'], 'files': list(FILES),
              'matchesBuiltExe': True, 'userDataExcluded': True}
    (OUTPUT / f'release-v{VERSION}-package.json').write_text(json.dumps(report, indent=2), 'utf-8')
    print(f'PASS: v{VERSION} signed manifest, SHA256, ZIP whitelist, embedded EXE hash; no user data', flush=True)
    print(json.dumps(report, indent=2), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--directory', type=Path, default=ROOT / 'package-exe/release' / ('v' + VERSION))
    parser.add_argument('--exe', type=Path, default=ROOT / 'package-exe/dist' / EXE_NAME)
    args = parser.parse_args()
    verify(args.directory, args.exe)
