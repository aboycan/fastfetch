"""Entry point of FastFetchHost.exe (console subsystem, required for stdio).

Chrome launches it with the caller origin as the first argument; install and
uninstall flags are handled by install_native_host.
"""

import sys


def main() -> int:
    args = sys.argv[1:]
    if args and args[0] in ("--install", "--uninstall", "--help", "-h"):
        from fastfetch.browser.install_native_host import main as install_main
        return install_main(args)
    from fastfetch.browser.native_messaging import main as host_main
    return host_main()


if __name__ == "__main__":
    sys.exit(main())
