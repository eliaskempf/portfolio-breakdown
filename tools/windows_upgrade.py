"""Pinned public previous-release inputs for synthetic Windows Setup upgrades."""
from pathlib import Path
import zipfile

from windows_bundle import download

BASELINE_VERSION = '0.4.2'
BASELINE_FILES = {
    f'portfolio-breakdown-{BASELINE_VERSION}-windows-x64-setup.exe':
        'b1087e5a7d9645487480c04ed1cba0675fa844dede24de9bf7fb756c10072e66',
    f'portfolio-breakdown-{BASELINE_VERSION}-windows-x64.zip':
        '60ddbc0e3c820ccae87a935a484755b38a2e084f5735471400b35d88d0a0c691',
}


def baseline(cache: Path) -> tuple[Path, Path]:
    """Verify released bytes before unpacking or executing; never use a user's install."""
    from hashlib import file_digest
    cache.mkdir(parents=True, exist_ok=True)
    for name, expected in BASELINE_FILES.items():
        destination = cache / name
        if not destination.exists():
            temporary = destination.with_suffix(destination.suffix + '.download')
            download('https://github.com/eliaskempf/portfolio-breakdown/releases/download/'
                     f'v{BASELINE_VERSION}/{name}', temporary)
            with temporary.open('rb') as stream:
                if file_digest(stream, 'sha256').hexdigest() != expected:
                    raise ValueError('Previous Windows release checksum mismatch.')
            temporary.replace(destination)
        with destination.open('rb') as stream:
            if file_digest(stream, 'sha256').hexdigest() != expected:
                raise ValueError('Previous Windows release checksum mismatch.')
    archive = cache / f'portfolio-breakdown-{BASELINE_VERSION}-windows-x64.zip'
    # Exact pinned public archive; extract only into a new owned directory.
    extracted = cache / 'extracted'
    extracted.mkdir(exist_ok=False)
    with zipfile.ZipFile(archive) as packaged:
        packaged.extractall(extracted)
    return (cache / f'portfolio-breakdown-{BASELINE_VERSION}-windows-x64-setup.exe',
            extracted / 'portfolio-app')
