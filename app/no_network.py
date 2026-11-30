import ctypes
import os
import sys

NETWORK_SYSCALLS = (
    "socket",
    "connect",
    "bind",
    "listen",
    "accept",
    "accept4",
    "sendto",
    "sendmsg",
    "recvfrom",
    "recvmsg",
    "socketcall",
    "io_uring_setup",
    "io_uring_enter",
    "io_uring_register",
)


def install_network_filter() -> None:
    # Unprivileged processes can install seccomp filters only after this bit is set.
    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl.argtypes = [
        ctypes.c_int,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_ulong,
    ]
    libc.prctl.restype = ctypes.c_int
    if libc.prctl(38, 1, 0, 0, 0) != 0:
        raise RuntimeError("Could not prevent privilege escalation before filtering syscalls.")

    library = ctypes.CDLL("libseccomp.so.2", use_errno=True)
    library.seccomp_init.argtypes = [ctypes.c_uint32]
    library.seccomp_init.restype = ctypes.c_void_p
    library.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    library.seccomp_syscall_resolve_name.restype = ctypes.c_int
    library.seccomp_rule_add.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_int,
        ctypes.c_uint,
    ]
    library.seccomp_rule_add.restype = ctypes.c_int
    library.seccomp_load.argtypes = [ctypes.c_void_p]
    library.seccomp_load.restype = ctypes.c_int
    library.seccomp_release.argtypes = [ctypes.c_void_p]

    # Start permissive, then return EPERM for network syscalls listed above.
    allow = 0x7FFF0000
    deny_network = 0x00050000 | 1
    context = library.seccomp_init(allow)
    if not context:
        raise RuntimeError("Could not initialize the worker network filter.")
    try:
        for name in NETWORK_SYSCALLS:
            number = library.seccomp_syscall_resolve_name(name.encode("ascii"))
            if number < 0:
                continue
            if library.seccomp_rule_add(context, deny_network, number, 0) != 0:
                raise RuntimeError(f"Could not block network syscall: {name}")
        if library.seccomp_load(context) != 0:
            raise RuntimeError("Could not install the worker network filter.")
    finally:
        library.seccomp_release(context)


def _set_test_resource_limits() -> None:
    import resource

    resource.setrlimit(resource.RLIMIT_CPU, (35, 40))
    resource.setrlimit(resource.RLIMIT_FSIZE, (1_000_000, 1_000_000))
    resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
    resource.setrlimit(resource.RLIMIT_NPROC, (32, 32))
    resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))


def _set_scanner_output_limit() -> None:
    import resource

    resource.setrlimit(resource.RLIMIT_FSIZE, (1_000_000, 1_000_000))


def main() -> None:
    args = sys.argv[1:]
    scanner_mode = bool(args and args[0] == "--semgrep")
    if scanner_mode:
        args = args[1:]
    if sys.platform.startswith("linux"):
        if scanner_mode:
            _set_scanner_output_limit()
        else:
            _set_test_resource_limits()
        install_network_filter()
    if not args:
        raise SystemExit("Expected a command after the network filter.")
    os.execv(args[0], args)


if __name__ == "__main__":
    main()
