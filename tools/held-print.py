#!/usr/bin/env python3
"""Hold PDFs locally until their PIN is entered, then submit them to CUPS."""

import argparse
import fcntl
import getpass
import os
import re
import stat
import subprocess
import sys
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt


MAGIC = b"BR310H01"
HEADER_SIZE = len(MAGIC) + 16 + 12
TAG_SIZE = 16
BLOCK_SIZE = 1024 * 1024


def default_spool():
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/Brother DCP-T310/Held Jobs"
    return Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "br310-held"


@contextmanager
def spool_lock(directory):
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError("Use a private spool directory owned by your account with mode 0700.")
    fd = os.open(directory / ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def derive_key(pin, salt):
    if re.fullmatch(r"[0-9]{6,12}", pin) is None:
        raise ValueError("Enter a PIN with 6 to 12 digits.")
    return Scrypt(salt=salt, length=32, n=2**16, r=8, p=1).derive(pin.encode("ascii"))


def hold(directory, source, pin):
    with source.open("rb") as pdf:
        return hold_pdf(directory, pdf, pin)


def hold_pdf(directory, pdf, pin):
    identifier = uuid.uuid4().hex
    salt, nonce = os.urandom(16), os.urandom(12)
    encryptor = Cipher(algorithms.AES(derive_key(pin, salt)), modes.GCM(nonce)).encryptor()
    header = MAGIC + salt + nonce
    encryptor.authenticate_additional_data(header + identifier.encode("ascii"))
    with spool_lock(directory):
        if b"%PDF-" not in pdf.read(1024):
            raise ValueError("Select a PDF file.")
        pdf.seek(0)
        with tempfile.NamedTemporaryFile(dir=directory, prefix=".new-") as pending:
            pending.write(header)
            for block in iter(lambda: pdf.read(BLOCK_SIZE), b""):
                pending.write(encryptor.update(block))
            pending.write(encryptor.finalize())
            pending.write(encryptor.tag)
            pending.flush()
            os.fsync(pending.fileno())
            os.link(pending.name, directory / (identifier + ".held"))
    return identifier


def read_encrypted(pdf, identifier, pin):
    header = pdf.read(HEADER_SIZE)
    if len(header) != HEADER_SIZE or not header.startswith(MAGIC):
        raise ValueError("The held job has an invalid header.")
    pdf.seek(-TAG_SIZE, os.SEEK_END)
    end = pdf.tell()
    tag = pdf.read(TAG_SIZE)
    if end <= HEADER_SIZE:
        raise ValueError("The held job is truncated.")
    key = derive_key(pin, header[len(MAGIC):len(MAGIC) + 16])
    aad = header + identifier.encode("ascii")
    return key, header[-12:], tag, aad, end


def decrypt(pdf, key, nonce, tag, aad, end):
    pdf.seek(HEADER_SIZE)
    decipher = Cipher(algorithms.AES(key), modes.GCM(nonce, tag)).decryptor()
    decipher.authenticate_additional_data(aad)
    while pdf.tell() < end:
        block = pdf.read(min(BLOCK_SIZE, end - pdf.tell()))
        if not block:
            raise ValueError("The held job is truncated.")
        yield decipher.update(block)
    decipher.finalize()


def job_path(directory, identifier, state):
    if re.fullmatch(r"[a-f0-9]{32}", identifier) is None:
        raise ValueError("Enter the job ID shown by the list command.")
    return directory / (identifier + "." + state)


def release(directory, identifier, queue, pin, retry=False):
    held = job_path(directory, identifier, "held")
    sending = job_path(directory, identifier, "sending")
    with spool_lock(directory):
        if sending.exists() and not retry:
            raise ValueError("Check Print Center for the previous submission before using --retry-confirmed.")
        path = sending if sending.exists() else held
        with path.open("rb") as pdf:
            encryption = read_encrypted(pdf, identifier, pin)
            # Verify all encrypted blocks before CUPS sees any of the document.
            for _ in decrypt(pdf, *encryption):
                pass
            if path == held:
                os.replace(held, sending)
            try:
                printer = subprocess.Popen(["lp", "-d", queue, "-t", f"Held PDF {identifier}", "-"],
                                           stdin=subprocess.PIPE)
            except FileNotFoundError:
                if path == held:
                    os.replace(sending, held)
                raise
            with printer:
                for block in decrypt(pdf, *encryption):
                    printer.stdin.write(block)
                printer.stdin.close()
                if printer.wait() != 0:
                    raise ValueError("CUPS submission failed. Check Print Center before retrying.")
        sending.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spool", type=Path, default=default_spool())
    command = parser.add_subparsers(dest="command", required=True)
    submit = command.add_parser("hold")
    submit.add_argument("pdf", type=Path)
    send = command.add_parser("release")
    send.add_argument("id")
    send.add_argument("--queue", required=True)
    send.add_argument("--retry-confirmed", action="store_true")
    command.add_parser("list")
    discard = command.add_parser("discard")
    discard.add_argument("id")
    args = parser.parse_args()
    try:
        if args.command == "hold":
            pin = getpass.getpass("New PIN (6–12 digits): ")
            if pin != getpass.getpass("Confirm PIN: "):
                raise ValueError("The PIN entries do not match.")
            print(hold(args.spool, args.pdf, pin))
        elif args.command == "release":
            release(args.spool, args.id, args.queue, getpass.getpass("PIN: "), args.retry_confirmed)
        else:
            with spool_lock(args.spool):
                if args.command == "list":
                    for path in sorted(args.spool.iterdir()):
                        if path.suffix in (".held", ".sending"):
                            print(path.stem, "held" if path.suffix == ".held" else "check Print Center")
                else:
                    candidates = [job_path(args.spool, args.id, state) for state in ("held", "sending")]
                    next(path for path in candidates if path.exists()).unlink()
    except InvalidTag:
        parser.exit(1, "held-print: incorrect PIN or damaged job.\n")
    except StopIteration:
        parser.exit(1, "held-print: job not found.\n")
    except (OSError, ValueError) as error:
        parser.exit(1, f"held-print: {error}\n")


if __name__ == "__main__":
    main()
