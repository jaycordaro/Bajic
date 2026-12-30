"""Starts Bajic: the arguments, and running commands without a window. No Qt in here.

    python bajic.py rtl --waves sim.fst --command "value top.q --at 60ns" --format json
"""
import argparse
import json
import os
import sys

import remote
import session


def _port(text):
    if not text.isascii() or not text.isdigit() or int(text[:9]) > 65535:
        raise argparse.ArgumentTypeError(f"{text} is not a port: 1 to 65535")
    return int(text)


def _name(text):
    if not remote.NAME.fullmatch(text):
        raise argparse.ArgumentTypeError(f"“{text}” cannot be a name: use letters, digits, _, - and . after a letter")
    return text


def arguments(argv=None):
    p = argparse.ArgumentParser(prog="bajic.py", description="Browse a SystemVerilog codebase as block diagrams.")
    p.add_argument("paths", nargs="*", help="folders, .sv/.v files or .f file lists; or one saved session (.bajic)")
    p.add_argument("-D", dest="defines", action="append", default=[], metavar="NAME[=VALUE]")
    p.add_argument("-I", dest="incdirs", action="append", default=[], metavar="DIR")
    p.add_argument("--lib", dest="library", action="append", default=[], metavar="FILE",
                   help="a cell library (.lib) for the area in the estimates")
    p.add_argument("--waves", metavar="FILE", help="a VCD or FST file recorded by a simulation")
    p.add_argument("--command", dest="commands", action="append", default=[], metavar="TEXT",
                   help='run a command without a window, such as "trace drivers top.q"; can be given again. '
                        '"help" lists them')
    p.add_argument("--format", choices=["text", "json"], help="how to write the results of --command")
    p.add_argument("--listen-local", dest="listen", nargs="?", type=_port, const=0, metavar="PORT",
                   help="let other programs on this computer run commands in the window, if they know the session "
                        "key; without PORT, the system chooses one")
    p.add_argument("--edit", action="store_true",
                   help="with --listen-local: they may also read the source again, open recordings, remove waves and "
                        "save the session")
    p.add_argument("--name", type=_name, help="with --listen-local: a name for the session, by which "
                   "programs always find it, such as bajic_mcp.py")
    argv = list(sys.argv[1:] if argv is None else argv)
    for i, word in enumerate(argv):              # what follows can also be a folder
        if word == "--listen-local" and not (argv[i + 1:] and argv[i + 1].isascii() and argv[i + 1].isdigit()):
            argv[i] = "--listen-local=0"
    args = p.parse_args(argv)
    args.saved = any(str(f).lower().endswith(session.SUFFIX) for f in args.paths)
    if args.saved and (len(args.paths) > 1 or args.defines or args.incdirs or args.library):
        p.error("a session names its own files, -D, -I and --lib; only --waves can be given with it")
    if args.edit and args.listen is None:
        p.error("--edit goes with --listen-local")
    if args.name and args.listen is None:
        p.error("--name goes with --listen-local")
    if args.listen is not None and args.commands:
        p.error("--listen-local needs the window, and --command has none")
    if args.format and not args.commands:
        p.error("--format goes with --command")
    return args


def leave(code):
    """End at once: tearing down slang's object graph prints pages of leak warnings."""
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except OSError:                              # nobody reads it any more
        pass
    os._exit(code)


def run_commands(argv=None):
    """If there are commands, run them and leave. Needs no display, and not even PyQt."""
    args = arguments(argv)
    if args.commands:
        leave(_run(args))


def _load(args):
    """The queries.Context for the files that were given."""
    import model
    import queries
    import waves
    from commands import CommandError
    paths, defines, incdirs, recording, chosen = args.paths, args.defines, args.incdirs, args.waves, None
    try:
        if args.saved:
            saved = session.read(paths[0])
            d, r = saved["design"], saved["recording"]
            paths, defines, incdirs = d["paths"], d["defines"], d["includes"]
            if r:
                recording, chosen = recording or r["file"], r["scopes"]
        design = model.load(paths, defines, incdirs) if paths else None
        dump = waves.load(recording) if recording else None
    except (model.LoadError, session.SessionError, OSError, RuntimeError, ValueError) as e:
        raise CommandError("LOAD_FAILED", str(e)) from e
    context = queries.Context(design, dump, chosen)
    if context.errors:
        print(f"bajic: the source has {context.errors} error{'s' * (context.errors != 1)}", file=sys.stderr)
    return context


def _run(args):
    """Run the commands in order, up to the first that fails. The exit code."""
    import traceback

    import command_text
    import commands
    machine = args.format == "json"

    def write(value):
        print(json.dumps(value, separators=(",", ":")), flush=True)
    if not machine:                              # names and paths can have any characters
        sys.stdout.reconfigure(errors="replace")
    sys.stderr.reconfigure(errors="replace")
    try:
        context = _load(args)
        for line in args.commands:
            name, params = commands.parse(line)
            result = commands.run(context, name, params)
            if machine:
                write(result)
            else:
                print(command_text.show(name, result), flush=True)
        return 0
    except commands.CommandError as e:
        failed = e
    except KeyboardInterrupt:
        return commands.STOPPED
    except BrokenPipeError:                      # such as "| head"
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return commands.FAILED
    except Exception as e:                       # a mistake in Bajic
        traceback.print_exc()
        failed = commands.CommandError("INTERNAL_ERROR", f"{type(e).__name__}: {e}")
    if machine:
        write(failed.as_dict())
    else:
        print(f"bajic: {failed.message}", file=sys.stderr)
        for c in failed.more.get("candidates", []):
            print(f"  {c}", file=sys.stderr)
    return failed.exit
