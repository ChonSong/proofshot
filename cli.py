#!/usr/bin/env python3
"""
proofshot/cli.py — CLI entry point for proofshot visual verification.

Commands:
    proofshot start --url <url> --seed <seed.js> --output <dir>
    proofshot capture --selector <sel> --output <file>
    proofshot stop --output <file.gif>
    proofshot pr <number> --url <url> --seed <seed.js> --comment <text>
"""
import argparse
import glob
import json
import os
import sys
import subprocess
from pathlib import Path
from datetime import datetime

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    print("ERROR: playwright not installed. Run: pip install playwright && playwright install chromium")
    sys.exit(1)


class ProofshotSession:
    """Manages a proofshot recording session."""

    def __init__(self, url: str, output_dir: str, seed: str = None):
        self.url = url
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.seed = seed
        self.playwright = None
        self.browser = None
        self.context = None
        self.page = None

    def start(self):
        """Start a new browser session with video recording."""
        self.playwright = sync_playwright().start()
        self.browser = self.playwright.chromium.launch(headless=True)
        self.context = self.browser.new_context(
            viewport={"width": 1280, "height": 800},
            record_video_dir=str(self.output_dir),
            record_video_size={"width": 1280, "height": 800},
        )
        self.page = self.context.new_page()
        print(f"Loading {self.url}...")
        self.page.goto(self.url, wait_until="domcontentloaded", timeout=45000)

        if self.seed:
            self._seed_data()

        self.page.wait_for_timeout(2000)
        print(f"Session started. Output: {self.output_dir}")
        return self

    def _seed_data(self):
        """Seed localStorage or page state."""
        if self.seed.endswith(".js"):
            seed_js = Path(self.seed).read_text()
            self.page.evaluate(seed_js)
            self.page.reload(wait_until="domcontentloaded")
            self.page.wait_for_timeout(1500)
        elif self.seed.endswith(".json"):
            seed_data = json.loads(Path(self.seed).read_text())
            for key, value in seed_data.items():
                self.page.evaluate(f"localStorage.setItem('{key}', JSON.stringify({json.dumps(value)}))")
            self.page.reload(wait_until="domcontentloaded")
            self.page.wait_for_timeout(1500)

    def inject(self, js: str):
        """Evaluate JS in page context without reloading."""
        self.page.evaluate(js)

    def load_extension(self, js_path: str):
        """Load a JS file onto the page (like a browser extension)."""
        path = Path(js_path)
        if path.exists():
            self.page.add_script_tag(path=str(path))
            self.page.wait_for_timeout(500)
            return True
        return False

    def capture(self, selector: str = None, output: str = None) -> str:
        """Capture a screenshot."""
        if not self.page:
            raise RuntimeError("Session not started. Call start() first.")

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        if output:
            path = self.output_dir / output
        else:
            path = self.output_dir / f"capture_{timestamp}.png"

        if selector:
            element = self.page.query_selector(selector)
            if element:
                element.screenshot(path=str(path))
            else:
                print(f"WARNING: Selector '{selector}' not found, capturing full page")
                self.page.screenshot(path=str(path))
        else:
            self.page.screenshot(path=str(path))

        print(f"Captured: {path}")
        return str(path)

    def stop(self, gif_output: str = None) -> dict:
        """Stop session and generate outputs."""
        if not self.browser:
            raise RuntimeError("Session not started.")

        # Find the video file
        video_files = sorted(glob.glob(str(self.output_dir / "page*.webm")), key=os.path.getmtime)

        result = {
            "video": video_files[-1] if video_files else None,
            "screenshots": [str(f) for f in self.output_dir.glob("capture_*.png")],
            "output_dir": str(self.output_dir),
        }

        # Close browser (finalizes video)
        self.context.close()
        self.browser.close()
        self.playwright.stop()

        # Generate GIF if requested
        if gif_output and result["video"]:
            gif_path = self.output_dir / gif_output
            self._video_to_gif(result["video"], str(gif_path))
            result["gif"] = str(gif_path)

        print(f"Session stopped. Video: {result['video']}")
        return result

    def _video_to_gif(self, video_path: str, gif_path: str):
        """Convert WebM to GIF using ffmpeg."""
        try:
            subprocess.run([
                "ffmpeg", "-i", video_path,
                "-vf", "fps=10,scale=800:-1:flags=lanczos,split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse",
                "-loop", "0",
                gif_path,
                "-y",
            ], capture_output=True, timeout=60)
            print(f"GIF generated: {gif_path}")
        except Exception as e:
            print(f"WARNING: GIF conversion failed: {e}")


# Release uploads go to the fork where the author has push access;
# the PR comment targets the PR's repo (--repo).
ASSETS_REPO = os.environ.get("PROOFSHOT_ASSETS_REPO", "ChonSong/hermes-webui-extensions")


def upload_to_release(pr_number: int, file_path: str, repo: str = ASSETS_REPO) -> str:
    """Upload a file to GitHub release assets. Returns the browser_download_url."""
    try:
        result = subprocess.run(
            ["gh", "release", "view", "grafiphy-assets", "--repo", repo, "--json", "url"],
            capture_output=True, text=True, timeout=30
        )
        if result.returncode != 0:
            subprocess.run(
                ["gh", "release", "create", "grafiphy-assets",
                 "--repo", repo,
                 "--title", "Grafiphy Assets",
                 "--notes", "Auto-generated visual evidence for PR reviews"],
                capture_output=True, timeout=30
            )

        asset_name = f"pr{pr_number}-{Path(file_path).name}"
        # Upload under the prefixed name so the later lookup by asset_name matches.
        # gh release upload uses the file's basename, so stage a renamed copy.
        staged = Path(file_path).parent / asset_name
        import shutil
        shutil.copy2(file_path, staged)
        try:
            result = subprocess.run(
                ["gh", "release", "upload", "grafiphy-assets", str(staged), "--clobber",
                 "--repo", repo],
                capture_output=True, text=True, timeout=60
            )
        finally:
            staged.unlink(missing_ok=True)
        if result.returncode == 0:
            result = subprocess.run(
                ["gh", "release", "view", "grafiphy-assets", "--repo", repo, "--json", "assets"],
                capture_output=True, text=True, timeout=30
            )
            if result.returncode == 0:
                assets = json.loads(result.stdout).get("assets", [])
                for asset in assets:
                    if asset["name"] == asset_name:
                        # browser_download_url renders as an image in GitHub comments
                        return asset.get("browser_download_url") or asset["url"]
        return None
    except Exception as e:
        print(f"WARNING: Upload failed: {e}")
        return None


def cmd_start(args):
    """Start a proofshot session."""
    session = ProofshotSession(args.url, args.output, args.seed)
    session.start()

    session_info = {
        "pid": os.getpid(),
        "url": args.url,
        "output_dir": args.output,
        "seed": args.seed,
        "started": datetime.now().isoformat(),
    }
    session_file = Path(args.output) / ".proofshot_session.json"
    session_file.write_text(json.dumps(session_info, indent=2))
    print(f"Session info saved to {session_file}")
    print("Use 'proofshot capture' and 'proofshot stop' to complete.")


def cmd_capture(args):
    """Capture a screenshot (requires active session)."""
    output = args.output or "/tmp/proofshot.png"
    session_dir = os.path.splitext(output)[0] + "_video"
    session = ProofshotSession(args.url, session_dir)
    session.start()
    session.capture(args.selector, output)
    session.stop()


def cmd_stop(args):
    """Stop session and generate outputs."""
    output_dir = Path(args.output or "/tmp/proofshot")
    video_files = sorted(glob.glob(str(output_dir / "page*.webm")), key=os.path.getmtime)

    if video_files:
        video = video_files[-1]
        print(f"Found video: {video}")
        if args.gif:
            ProofshotSession._video_to_gif(None, video, str(output_dir / args.gif))
    else:
        print("No video files found. Make sure to start a session first.")


def cmd_pr(args):
    """Full PR workflow: drive the REAL extension on the running WebUI -> capture steps -> upload -> comment."""
    output_dir = args.output or f"/tmp/proofshot-pr{args.number}"
    session = ProofshotSession(args.url, output_dir, args.seed)
    session.start()

    # The extension toolbar is rendered by the real deployed extension on the dev instance.
    # Wait for it to be interactive.
    print("Waiting for chat-tiling toolbar (real extension on dev instance)...")
    try:
        session.page.wait_for_selector('#ext-tiling-toolbar.ext-tiling-toolbar--visible, button[aria-label="Split in 2"]', timeout=15000)
    except Exception:
        print("WARNING: toolbar not found; continuing with real page")
    session.page.wait_for_timeout(800)

    # Step 1: baseline (grid hidden)
    session.capture(output="step-01-baseline.png")

    # Step 2: split in 2 (2x1)
    session.page.click('button[aria-label="Split in 2"]')
    session.page.wait_for_timeout(700)
    session.capture(output="step-02-grid-2x1.png")

    # Step 3: split in 4 (2x2)
    session.page.click('button[aria-label="Split in 4"]')
    session.page.wait_for_timeout(700)
    session.capture(output="step-03-grid-2x2.png")

    # Step 4: split in 6 (3x2)
    session.page.click('button[aria-label="Split in 6"]')
    session.page.wait_for_timeout(700)
    session.capture(output="step-04-grid-3x2.png")

    # Step 5: close tiling (state restored)
    session.page.click('button[aria-label="Close tiling"]')
    session.page.wait_for_timeout(700)
    session.capture(output="step-05-state-restored.png")

    result = session.stop(gif_output="proofshot.gif")

    print(f"\nProofshot complete for PR #{args.number}")
    print(f"  Video: {result.get('video')}")
    print(f"  GIF: {result.get('gif')}")

    # Upload only the GIF
    gif_url = None
    if result.get("gif"):
        gif_url = upload_to_release(args.number, result["gif"])

    # Post PR comment using browser_download_url (renders in GitHub comments)
    if gif_url:
        lines = [
            f"## Proofshot visual evidence — PR #{args.number}",
            "",
            f"![]({gif_url})",
            "",
            "---",
            "_Captured via `proofshot/cli.py` against the running WebUI at :8788 — extension as deployed._",
        ]
        comment = "\n".join(lines)
        print(f"\nPR comment body ({len(lines)} lines)")
        try:
            subprocess.run(
                ["gh", "pr", "comment", str(args.number),
                 "--repo", args.repo,
                 "--body", comment],
                capture_output=True, timeout=30
            )
            print(f"  Comment posted to PR #{args.number}")
        except Exception as e:
            print(f"  WARNING: PR comment post failed: {e}")

    return result


def main():
    parser = argparse.ArgumentParser(prog="proofshot", description="Proofshot visual verification CLI")
    subparsers = parser.add_subparsers(dest="command", help="Command to run")

    start_parser = subparsers.add_parser("start", help="Start a recording session")
    start_parser.add_argument("--url", required=True, help="URL to load")
    start_parser.add_argument("--seed", help="Seed data file (.js or .json)")
    start_parser.add_argument("--output", default="/tmp/proofshot", help="Output directory")

    capture_parser = subparsers.add_parser("capture", help="Capture a screenshot")
    capture_parser.add_argument("--url", required=True, help="URL to load")
    capture_parser.add_argument("--selector", help="CSS selector to capture")
    capture_parser.add_argument("--output", help="Output file path")

    stop_parser = subparsers.add_parser("stop", help="Stop session and generate GIF")
    stop_parser.add_argument("--output", default="/tmp/proofshot", help="Output directory")
    stop_parser.add_argument("--gif", default="proofshot.gif", help="GIF output filename")

    pr_parser = subparsers.add_parser("pr", help="Full PR workflow")
    pr_parser.add_argument("number", type=int, help="PR number")
    pr_parser.add_argument("--repo", default="hermes-webui/hermes-webui-extensions",
                           help="Repo the PR lives in (comment target)")
    pr_parser.add_argument("--url", required=True, help="URL to load")
    pr_parser.add_argument("--seed", help="Seed data file (.js or .json)")
    pr_parser.add_argument("--output", help="Output directory")
    pr_parser.add_argument("--comment", help="Comment text to post")

    args = parser.parse_args()

    if args.command == "start":
        cmd_start(args)
    elif args.command == "capture":
        cmd_capture(args)
    elif args.command == "stop":
        cmd_stop(args)
    elif args.command == "pr":
        cmd_pr(args)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
