"""The board's identity at FLEX+: the key and the signing request, the bundle FLEX+ issues for it,
and a try of both from this computer.

The private key is made here and stays in the device's folder. It is never sent to the page.
"""

import base64
import binascii
import io
import json
import re
import zipfile

from esp32_ct import load_script, SECRETS_FILE
from workspace import UserError, write_private

FOLDER = "bundle"
CSR, KEY = "device.csr", "private-key.pem"
CERTIFICATE, ROOT_CA, THING = "certificate.pem", "AmazonRootCA1.pem", "thing.json"
NAMES = (CERTIFICATE, ROOT_CA, THING, KEY)
FILE_LIMIT = 64 * 1024  # each is a few kilobytes
ZIP_LIMIT = 1024 * 1024
TRY_SECONDS = 8  # mosquitto_sub shows what it did only once it ends, so this is how long a try takes


def fault(message):
    return UserError(message, {"bundle": message})


def make_request(runner, folder, device_id, again=False):
    """Make the private key and the signing request, or return the request that is already there. A
    new key makes a certificate that was issued for the old one useless, so only on request."""
    place = folder / FOLDER
    place.mkdir(mode=0o700, exist_ok=True)
    has_key, has_csr = (place / KEY).is_file(), (place / CSR).is_file()
    if has_key and not has_csr and not again:
        raise UserError("There is a private key here already, the one FLEX+ generated. FLEX+ cannot give it again.",
                        {"key": "exists"}, status=409)
    if again or not has_key:
        new_key, new_csr = place / f"new-{KEY}", place / f"new-{CSR}"
        code, output = runner.run(
            ["openssl", "req", "-new", "-newkey", "rsa:2048", "-nodes", "-keyout", new_key, "-out", new_csr,
             "-subj", f"/CN={device_id}"],
            umask=0o077,
        )
        if code != 0 or not new_key.is_file() or not new_csr.is_file():
            raise UserError(f"openssl could not make the key: {output.strip()[-300:]}", status=500)
        new_key.chmod(0o600)
        new_key.replace(place / KEY)
        new_csr.replace(place / CSR)
    return (place / CSR).read_text()


def unpack(files):
    """The bundle's files by name, from what the page sent: a ZIP, or the files themselves, each as
    {"name": ..., "data": base64}. Nothing is written, and any other file is left out."""
    if not isinstance(files, list) or not files or len(files) > 10:
        raise fault("Choose the ZIP, or the files FLEX+ gave you.")
    found = {}

    def add(name, data):
        if name in found:
            raise fault(f"There are two files named {name}. Add one bundle at a time.")
        if len(data) > FILE_LIMIT:
            raise fault(f"{name} is far too large to be FLEX+'s.")
        try:
            found[name] = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise fault(f"{name} is not a text file.")

    for file in files:
        try:
            name, data = str(file["name"]), base64.b64decode(file["data"], validate=True)
        except (KeyError, TypeError, ValueError, binascii.Error):
            raise fault("A file did not arrive whole. Add it again.")
        if data[:4] == b"PK\x03\x04":
            if len(data) > ZIP_LIMIT:
                raise fault(f"{name} is far too large to be FLEX+'s bundle.")
            for inner, content in read_zip(name, data):
                add(inner, content)
        elif name in NAMES:
            add(name, data)
    if not found:
        raise fault("None of these is a file of the bundle: " + ", ".join(NAMES) + ".")
    return found


def read_zip(zip_name, data):
    """Only the four files, at the top of the ZIP or in one folder in it. Read in memory and up to
    the limit, whatever size the ZIP says they have; no path in it is ever used."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for info in archive.infolist():
                match = re.fullmatch(r"(?:([^/\\]+)/)?([^/\\]+)", info.filename)
                if not match or match.group(2) not in NAMES or match.group(1) in ("..", ".", "__MACOSX"):
                    continue
                with archive.open(info) as file:
                    yield match.group(2), file.read(FILE_LIMIT + 1)
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError, OSError, ValueError, zipfile.zlib.error):
        raise fault(f"{zip_name} cannot be read. Download it from FLEX+ again.")


def public_key(runner, command, pem, name):
    code, output = runner.run(command, data=pem.encode())
    match = re.search(r"-----BEGIN PUBLIC KEY-----.+?-----END PUBLIC KEY-----", output, re.DOTALL)
    if code != 0 or not match:
        raise fault(f"openssl cannot read {name}. Download it from FLEX+ again.")
    return "".join(match.group().split())


def check(runner, files, device_id, own_key):
    """Check a bundle for this device. own_key is the key made here, if any; one in the bundle goes
    first. Returns thing.json's content and the key that belongs to the certificate."""
    files = dict(files)
    if KEY not in files and own_key:
        files[KEY] = own_key
    missing = [name for name in NAMES if name not in files]
    if missing == [KEY]:
        raise fault(f"{KEY} is missing. Add it, or make the key and the signing request here first.")
    if missing:
        raise fault("Missing: " + ", ".join(missing) + ". Add every file FLEX+ gave you.")
    for name in (CERTIFICATE, ROOT_CA):
        if not re.search(r"-----BEGIN CERTIFICATE-----.+-----END CERTIFICATE-----", files[name], re.DOTALL):
            raise fault(f"{name} does not hold a certificate.")
    if "ENCRYPTED" in files[KEY]:
        raise fault(f"{KEY} has a password. The board needs a key without one.")
    if not re.search(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.+-----END [A-Z ]*PRIVATE KEY-----", files[KEY], re.DOTALL):
        raise fault(f"{KEY} does not hold a private key.")
    try:
        thing = json.loads(files[THING])
    except ValueError:
        thing = None
    if not isinstance(thing, dict):
        raise fault(f"{THING} is not a JSON object.")
    if thing.get("thing_name") != device_id:
        raise fault(f"This bundle is for {str(thing.get('thing_name'))[:128]}, and this board is {device_id}. "
                    "FLEX+ refuses a board under another id.")
    endpoint = thing.get("endpoint")
    if not isinstance(endpoint, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}", endpoint):
        raise fault(f"{THING} has no endpoint, the address of FLEX+'s broker.")
    public_key(runner, ["openssl", "x509", "-pubkey", "-noout"], files[ROOT_CA], ROOT_CA)
    certified = public_key(runner, ["openssl", "x509", "-pubkey", "-noout"], files[CERTIFICATE], CERTIFICATE)
    if certified != public_key(runner, ["openssl", "pkey", "-pubout"], files[KEY], KEY):
        raise fault("The certificate belongs to another private key. Was the key made again after the signing "
                    "request was sent, or on another computer?")
    return thing, files


def save(runner, folder, device_id, sent):
    """Check what the page sent and keep it in the device's folder. Returns what may be shown of it."""
    place = folder / FOLDER
    own = place / KEY
    own_key = own.read_text(encoding="utf-8") if own.is_file() else None
    thing, files = check(runner, unpack(sent), device_id, own_key)
    place.mkdir(mode=0o700, exist_ok=True)
    if own_key is None or files[KEY].strip() != own_key.strip():
        (place / CSR).unlink(missing_ok=True)  # a request for a key that is not the board's
    for name in NAMES:
        write_private(place / name, files[name].strip() + "\n")
    return {key: str(thing.get(key) or "") for key in ("thing_name", "endpoint", "environment", "certificate_id")}


def identity(folder):
    """The stored bundle as a Shelly takes it: the three files' text, and the broker's address."""
    place = folder / FOLDER
    names = {"root": ROOT_CA, "certificate": CERTIFICATE, "key": KEY}
    return {"endpoint": json.loads((place / THING).read_text(encoding="utf-8"))["endpoint"],
            **{part: (place / name).read_text(encoding="utf-8") for part, name in names.items()}}


def write_identity(folder, device_id):
    """Put the bundle into secrets.yaml, with the same code as bundle-to-secrets.py."""
    place = folder / FOLDER
    thing = json.loads((place / THING).read_text(encoding="utf-8"))
    load_script("bundle-to-secrets").write_identity(
        folder / SECRETS_FILE, device_id, thing["endpoint"],
        *((place / name).read_text(encoding="utf-8") for name in (ROOT_CA, CERTIFICATE, KEY)),
    )


def try_step(folder, device_id):
    place = folder / FOLDER
    endpoint = json.loads((place / THING).read_text(encoding="utf-8"))["endpoint"]
    return ("Connect to FLEX+", [
        "mosquitto_sub", "-h", endpoint, "-p", "8883", "-V", "mqttv311",
        "--cafile", str(place / ROOT_CA), "--cert", str(place / CERTIFICATE), "--key", str(place / KEY),
        "-i", device_id, "-t", f"{device_id}/ems/cmd", "-q", "1", "-W", str(TRY_SECONDS), "-d",
    ])


def try_result(lines):
    """What the try says, from mosquitto_sub's output: whether it is right, None while it is not known,
    and a sentence for the page."""
    output = "\n".join(lines)
    refused = re.search(r"CONNACK \((\d+)\)", output)
    if refused and refused.group(1) != "0":
        return False, ("FLEX+'s broker refused the device. Is the device id another one, or was its identity revoked? After a revoke, open the "
                       "device on the Devices page in FLEX+, choose Issue identity, and add the new bundle in part 2: the device id stays the same.")
    subscribed = re.search(r"Subscribed \(mid: \d+\): (\d+)", output)
    if subscribed:
        if int(subscribed.group(1)) >= 128:
            return False, "The broker let the device in, and refused its command topic."
        return True, "The broker accepts the certificate, the key and the device id."
    if "certificate verify failed" in output:
        return None, f"This computer does not recognise the broker. Are {ROOT_CA} and {THING} from the same bundle?"
    if re.search(r"alert|connection was lost", output):
        return None, ("The broker closed the connection before it answered. It does this when the certificate is not active "
                      "at FLEX+, or when the device id is another one.")
    return None, "No connection. Check this computer's network, and that it may connect out on port 8883."
