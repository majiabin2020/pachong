"""CLI entry point: python -m pachong

Usage:
    python -m pachong --guide xiaohongshu
    python -m pachong --validate xiaohongshu "cookie_string"
    python -m pachong --list
"""

import sys

from pachong.cookie import get_cookie_guide, validate_cookie, COOKIE_GUIDES


def main():
    if len(sys.argv) < 2:
        print("Usage: python -m pachong [--guide PLATFORM | --validate PLATFORM COOKIE | --list]")
        sys.exit(1)

    cmd = sys.argv[1]

    if cmd == '--guide' or cmd == '-g':
        if len(sys.argv) < 3:
            print("Usage: python -m pachong --guide PLATFORM")
            print("Platforms: %s" % ', '.join(COOKIE_GUIDES.keys()))
            sys.exit(1)
        platform = sys.argv[2]
        if platform == 'all':
            for p in COOKIE_GUIDES:
                get_cookie_guide(p)
                print()
        else:
            get_cookie_guide(platform)

    elif cmd == '--validate' or cmd == '-v':
        if len(sys.argv) < 4:
            print("Usage: python -m pachong --validate PLATFORM COOKIE")
            sys.exit(1)
        platform = sys.argv[2]
        cookie = sys.argv[3]
        result = validate_cookie(platform, cookie)
        if result['valid']:
            print("[OK] Cookie valid! Found %d/%d required fields" % (
                len(result['found']), len(result['found']) + len(result['missing'])))
            print("     Detected: %s" % ', '.join(result['found']))
        else:
            print("[WARN] Cookie validation failed")
            print("     %s" % result['tips'])
            if result['missing']:
                print("     Missing: %s" % ', '.join(result['missing']))

    elif cmd == '--list' or cmd == '-l':
        print("Supported platforms:")
        for platform, info in COOKIE_GUIDES.items():
            print("  %-15s %s" % (platform, info['name']))

    else:
        print("Unknown command: %s" % cmd)
        print("Usage: python -m pachong [--guide PLATFORM | --validate PLATFORM COOKIE | --list]")
        sys.exit(1)


if __name__ == '__main__':
    main()
