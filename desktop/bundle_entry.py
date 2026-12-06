"""Entry point for the self-contained CLI shipped in desktop resources."""
import os
import sys

if sys.argv[1:2] == ["__terminal__"]:
    from freehand.terminal_child import main
    main()
else:
    # The bundled OpenSSL can point at the build machine's Homebrew CA path, even on Macs without Homebrew.
    if sys.platform == "darwin" and "SSL_CERT_FILE" not in os.environ and "SSL_CERT_DIR" not in os.environ:
        system_ca = "/etc/ssl/cert.pem"
        if os.path.isfile(system_ca):
            os.environ["SSL_CERT_FILE"] = system_ca

    from freehand.cli import main
    raise SystemExit(main())
