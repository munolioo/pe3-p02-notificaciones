import sys

# La consola de Windows no es UTF-8 por defecto: sin esto, «→» o «á» rompen los print.
sys.stdout.reconfigure(encoding="utf-8")
