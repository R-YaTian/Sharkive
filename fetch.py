from pathlib import Path
import subprocess
import shutil
import stat
import os


# Cheat buildid blacklist, keyed by title ID
CHEAT_BUILDID_BLACKLIST = {
    "0100EB60159E4000": ["9e47489ddafa3530"],
    "01004B100AF18000": ["BF963CA291D09C51"],
    "010069C01AB82000": ["BF963CA291D09C51", "DEF7D50343261C61"],
    "01002F7013224000": ["BFD5BD430097654C", "D5E60CEDFEECDC41", "D626F7A72AF54744"],
    "0100CDC013238000": ["BFD5BD430097654C", "54DE72AFB1AFCC43"],
    "010015600EFB6000": ["DC72232650D79885"],
    "01000CE00CBB8000": ["FE248225DAB0BC4A"],
    "01006C300E9F0000": ["6B54B4BE4B1771F4"],
    "0100ABF008968000": ["0123456789ABCDEF"],
    "01007EA015520000": ["018f3a9582c69140"],
    "01005EA01C0FC000": ["CF18321E388FE490", "D91C67509C6AED8D"],
    "0100B28014132000": ["5AD84EFD9D28FDDE"],
    "0100720008ED2000": ["FE906F0365D9DCFE"],
    "010056901ED1A000": ["BA5C311BACCD1480", "FE3816FA8946E340"],
    "010006800E13A000": ["FA302AD3E2CCA94B"],
    "010050F00BC1A000": ["FB4239AA962B429B"],
    "010051C0134F8000": ["FBE93AAAA4C11567"],
    "0100A3501946E000": ["FDFA9A52DFA8D915"],
}


# Suspected invalid build IDs that should be treated with caution during processing
SUSPECTED_INVALID_BUILD_IDS = {
    "42481AFD45D3D4F1",
    "116A8E9D8DE993B7",
}


def get_proxy_config():
    """Get proxy configuration from environment variables"""
    proxies = {}

    # Check http_proxy environment variable
    http_proxy = os.getenv('http_proxy') or os.getenv('HTTP_PROXY')
    if http_proxy:
        proxies['http'] = http_proxy
        print(f"Using http_proxy: {http_proxy}")

    # Check https_proxy environment variable
    https_proxy = os.getenv('https_proxy') or os.getenv('HTTPS_PROXY')
    if https_proxy:
        proxies['https'] = https_proxy
        print(f"Using https_proxy: {https_proxy}")

    return proxies if proxies else None


def clone_repo_to_tmp(repo_url, repo_name):
    """Clone git repository to tmp folder with proxy configuration"""
    tmp_dir = Path("tmp")
    clone_dir = tmp_dir / repo_name

    # Create tmp folder if it doesn't exist
    tmp_dir.mkdir(parents=True, exist_ok=True)

    # Get proxy configuration
    proxies = get_proxy_config()

    try:
        print(f"Starting clone: {repo_url}")

        # Prepare git command
        clone_cmd = ["git", "clone", repo_url, str(clone_dir)]

        # Configure proxy for git if available
        env = os.environ.copy()
        if proxies:
            if 'https' in proxies:
                env['https_proxy'] = proxies['https']
                env['HTTPS_PROXY'] = proxies['https']
            if 'http' in proxies:
                env['http_proxy'] = proxies['http']
                env['HTTP_PROXY'] = proxies['http']

        # Execute git clone
        result = subprocess.run(
            clone_cmd,
            env=env,
            capture_output=True,
            text=True,
            timeout=300
        )

        if result.returncode == 0:
            print(f"✓ Clone completed: {clone_dir}")
            return True
        else:
            print(f"✗ Clone failed:")
            print(f"  stdout: {result.stdout}")
            print(f"  stderr: {result.stderr}")
            return False

    except subprocess.TimeoutExpired:
        print("✗ Clone timeout (exceeded 300 seconds)")
        return False
    except Exception as e:
        print(f"✗ Clone error: {e}")
        return False


def download_file_to_tmp(url, dest_name):
    import requests
    output_dir = Path("tmp")
    output_file = output_dir / dest_name

    # Create tmp folder if it doesn't exist
    output_dir.mkdir(parents=True, exist_ok=True)

    try:
        print(f"Starting download: {url}")

        # Get proxy configuration
        proxies = get_proxy_config()

        # Download file
        response = requests.get(url, proxies=proxies, timeout=30)
        response.raise_for_status()

        # Save file
        with open(output_file, 'wb') as f:
            f.write(response.content)

        print(f"✓ Download completed: {output_file}")
        print(f"  File size: {output_file.stat().st_size / (1024*1024):.2f} MB")
        return True

    except requests.exceptions.RequestException as e:
        print(f"✗ Download failed: {e}")
        return False


def merge_cheats(src_dir, dest_dir):
    """Merge cheats from src_dir into dest_dir in new-file mode."""
    src_switch_dir = Path(src_dir)
    dest_switch_dir = Path(dest_dir)

    # Collect warning messages
    warnings = []

    if not src_switch_dir.exists():
        print(f"Error: {src_switch_dir} does not exist")
        return False

    try:
        print(f"Starting merge: {src_switch_dir} -> {dest_switch_dir}")
        dest_switch_dir.mkdir(parents=True, exist_ok=True)

        for title_dir in src_switch_dir.iterdir():
            if not title_dir.is_dir():
                continue

            folder_name = title_dir.name
            # Check if starts with 0100
            if not folder_name.startswith("0100"):
                msg = f"Warning: Folder '{folder_name}' does not start with 0100, skipped"
                warnings.append(msg)
                continue

            # Check if folder name length is 16 characters
            if len(folder_name) != 16:
                msg = f"Warning: Folder '{folder_name}' length is not 16 characters, skipped"
                warnings.append(msg)
                continue

            src_cheats_dir = title_dir / "cheats"
            if not src_cheats_dir.is_dir():
                msg = f"Warning: Folder '{folder_name}' does not have cheats subfolder, skipped"
                # warnings.append(msg)
                continue

            # Merge update cheats into the base game's Title ID directory.
            if folder_name[-3] == "8":
                folder_name = folder_name[:-3] + "0" + folder_name[-2:]

            dest_title_dir = dest_switch_dir / folder_name
            if not dest_title_dir.exists():
                dest_title_dir.mkdir(parents=True, exist_ok=True)

            dest_cheats_dir = dest_title_dir / "cheats"
            if not dest_cheats_dir.exists():
                dest_cheats_dir.mkdir(parents=True, exist_ok=True)
                print(f"Created folder: {folder_name}/cheats")

            for file_path in src_cheats_dir.iterdir():
                if not file_path.is_file():
                    continue

                dest_file = dest_cheats_dir / file_path.name
                if dest_file.exists():
                    continue

                # Get filename without extension
                name_without_ext = file_path.stem

                # Check if filename (without extension) length is 16 characters
                if len(name_without_ext) != 16:
                    is_hex = all(char in "0123456789abcdef" for char in name_without_ext.casefold())
                    # Silently skip non-hex names and 64-character build IDs.
                    if is_hex and len(name_without_ext) != 64:
                        msg = f"  Warning: File '{file_path.name}' (without extension) length is not 16 characters, skipped"
                        warnings.append(msg)
                    continue

                if name_without_ext.startswith("0100"):
                    warnings.append(
                        f"  Warning: Suspicious cheat file '{title_dir.name}/cheats/{file_path.name}' "
                        "has a build ID starting with 0100, skipped"
                    )
                    continue

                # Skip title cheat files whose build ID matches the title ID
                if name_without_ext.casefold() == folder_name.casefold():
                    msg = f"  Warning: {name_without_ext} is equal to title id, skipped"
                    # warnings.append(msg)
                    continue

                if " " in name_without_ext or name_without_ext == "0000000000000000":
                    msg = f"  Warning: {name_without_ext} -> This build id is invalid due to containing spaces or being all zeros"
                    warnings.append(msg)
                    continue

                blacklisted_buildids = CHEAT_BUILDID_BLACKLIST.get(folder_name.upper(), ())
                if any(name_without_ext.casefold() == buildid.casefold() for buildid in blacklisted_buildids):
                    msg = f"  Warning: {name_without_ext} is blacklisted for title id {folder_name}, skipped"
                    warnings.append(msg)
                    continue

                if name_without_ext.casefold() in (bid.casefold() for bid in SUSPECTED_INVALID_BUILD_IDS):
                    msg = f"  Warning: {name_without_ext} is suspected to be an invalid build ID, skipped"
                    warnings.append(msg)
                    continue

                shutil.copy2(file_path, dest_file)
                print(f"  Copied: {file_path.name}")

        print("✓ Merge completed")

        return warnings
    except OSError as exc:
        print(f"✗ Merge failed: {exc}")
        return []


def cleanup_tmp():
    """Clean up the tmp folder and all its contents"""
    tmp_dir = Path("tmp")

    def handle_remove_readonly(func, path, exc):
        os.chmod(path, stat.S_IWRITE)
        func(path)

    try:
        if tmp_dir.exists():
            print(f"Cleaning up: {tmp_dir}")
            shutil.rmtree(tmp_dir, onerror=handle_remove_readonly)
            print(f"✓ Cleanup completed")
            return True
        else:
            print(f"Warning: {tmp_dir} does not exist, skipped cleanup")
            return True

    except Exception as e:
        print(f"✗ Cleanup failed: {e}")
        return False
