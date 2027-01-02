"""Logs in like a game client and keeps the connection to the game server.

Only the packet types in ALLOWED can ever be sent. Everything that could move gil or items to
another player (bazaar, sending mail, dropping items) is left out. Mail can only be received, and trading
with NPCs only works with those of a mission. Only the shopkeepers (seller.py) have a bazaar, for the prices in sellers.json. Things can be put on the auction house, for prices from
catalogue.json (see town.py). The one exception is gil, and only to the other AI players, checked by character number
rather than by name. No chat message, bug or AI answer can make a character give a person anything.
Ordinary shops are allowed, and "talk" only works on the shopkeepers in catalogue.json.
"""
import hashlib
import json
import logging
import re
import socket
import ssl
import struct
import time

from .crypto import Blowfish, huffman_decode, huffman_encode

log = logging.getLogger("net")
HEADER = 28

ALLOWED = {
    0x00A: "enter zone", 0x00C: "zone loaded", 0x00D: "leaving zone", 0x011: "zone entered",
    0x015: "position", 0x016: "ask about an entity", 0x01A: "action", 0x036: "hand a mission item to an NPC", 0x037: "use an item on itself", 0x03A: "sort own bag", 0x042: "pass on treasure", 0x04D: "take mail", 0x04E: "auction house", 0x050: "equip own gear",
    0x05B: "end cutscene", 0x05E: "zone line", 0x061: "ask own status", 0x06E: "party invite", 0x06F: "leave party", 0x070: "break up its own party",
    0x074: "answer party invite", 0x077: "level sync, or make a person leader", 0x083: "buy from a shop", 0x084: "ask a shop's price", 0x085: "sell to a shop", 0x0B5: "chat", 0x0B6: "tell", 0x0D2: "where the party is on the map", 0x0DC: "own config",
    0x0DD: "check", 0x0E0: "search comment", 0x0E7: "log out", 0x0E8: "rest", 0x100: "change jobs",
}
TALK = 0x00
MAKE_LEADER, LEVEL_SYNC, END_SYNC = 0, 6, 7
ALLOWED_ACTIONS = {TALK, 0x02, 0x03, 0x04, 0x07, 0x09, 0x0B, 0x0D, 0x0F}
# Trading: anyone's trade can be cancelled; the rest only works with another AI player.
TRADE_REQUEST, TRADE_ANSWER, TRADE_OFFER, GIL = 0x032, 0x033, 0x034, 0xFFFF
TRADE_START, TRADE_ACCEPT = 0, 2
TRADE_CANCEL = (0x033, struct.pack("<IHH", 1, 0, 0))


GO_TO_PATIENT = re.compile(rb"!pl ((go|near) \d{1,9} \d{1,3}|look \d{1,9}|home \d{1,3})\0")    # the healers' own command (healer.py)
CALL_RAISER = re.compile(rb"!pl raise \d{1,9}\0")             # anyone with a person to raise in the party (rescue.py)
GO_TO_PLACE = re.compile(rb"!ai go \d{1,3}\0")              # and from a town to an outpost (teleports.py)
GO_BACK = re.compile(rb"!ai back( -?\d{1,4}\.\d){3}\0")     # and to the entrance of the zone it is stuck in
FIRST_MONSTER = 0x1000000                # characters have lower numbers than monsters and shopkeepers


class LoginError(Exception):
    pass


class Refused(Exception):
    """The character tried to do something it is never allowed to do."""


def check_allowed(kind, body, char_id, vendors=(), friends=(), asked_by=None, trading_with=None, prices=(), heals=False, bids={}):
    if (kind, bytes(body)) == TRADE_CANCEL:
        return
    if kind == TRADE_REQUEST and struct.unpack_from("<I", body)[0] in friends:
        return
    if kind == TRADE_ANSWER:
        answer = struct.unpack_from("<I", body)[0]
        if (answer == TRADE_START and asked_by in friends) or (answer == TRADE_ACCEPT and trading_with in friends):
            return
    if kind == TRADE_OFFER and trading_with in friends and struct.unpack_from("<HBB", body, 4) == (GIL, 0, 0):
        return
    if kind in (TRADE_REQUEST, TRADE_ANSWER, TRADE_OFFER):
        raise Refused("only gil is traded, and only with the other AI players")
    if prices and kind in (0x109, 0x10A, 0x10B):
        if kind == 0x10A and struct.unpack_from("<I", body, 4)[0] not in (0, *prices):
            raise Refused("bazaar prices come from the price list")
        return
    if kind not in ALLOWED:
        raise Refused(f"packet {kind:#05x} is never sent")
    if kind == 0x01A and struct.unpack_from("<H", body, 6)[0] not in ALLOWED_ACTIONS:
        raise Refused(f"action {struct.unpack_from('<H', body, 6)[0]:#x} is never sent")
    if kind == 0x01A and struct.unpack_from("<H", body, 6)[0] == TALK and struct.unpack_from("<I", body)[0] not in vendors:
        raise Refused("only shopkeepers are talked to")
    if kind == 0x036 and struct.unpack_from("<I", body)[0] not in vendors:
        raise Refused("items are only handed to the NPCs of a mission")
    if kind == 0x04D and body[0] not in (0x01, 0x05, 0x06, 0x0A, 0x0E, 0x0F):
        raise Refused("mail is only taken, never sent")
    if kind == 0x04D and body[0] in (0x01, 0x05, 0x06, 0x0A) and body[1] != 1:
        raise Refused("only the incoming mail is opened")
    if kind == 0x04E and body[0] == 0x0E:
        price, item, _, single = struct.unpack_from("<IHHI", body, 4)
        if single != 1 or bids.get(item) != price:
            raise Refused("only gear from the price list is bought on the auction house, at that price")
    elif kind == 0x04E and body[0] not in (0x04, 0x0A, 0x0B):
        raise Refused("the auction house is only used to sell, and to buy gear")
    if kind == 0x100 and (len(body) != 4 or body[0] > 22 or body[1] > 22):
        raise Refused("not a job")
    if kind == 0x077 and (len(body) != 20 or body[16] != 0 or body[17] not in (MAKE_LEADER, LEVEL_SYNC, END_SYNC)):
        raise Refused("the party leader only sets the level sync or makes a person leader")
    if kind == 0x077 and body[17] == MAKE_LEADER and body[:1] in (b"[", b"\0"):
        raise Refused("only a person is made leader")
    if kind == 0x0DD and struct.unpack_from("<I", body)[0] < FIRST_MONSTER:
        raise Refused("only monsters are checked: checking a person would show their gear")
    if kind == 0x037 and struct.unpack_from("<I", body)[0] != char_id:
        raise Refused("items are never used on anyone else")
    if kind in (0x0B5, 0x0B6):
        text = body[2:] if kind == 0x0B5 else body[17:]
        # "!" starts a server command such as !hardcore
        if heals and kind == 0x0B5 and GO_TO_PATIENT.fullmatch(text):
            return
        if kind == 0x0B5 and (CALL_RAISER.fullmatch(text) or GO_TO_PLACE.fullmatch(text) or GO_BACK.fullmatch(text)):
            return
        if text.lstrip()[:1] in (b"!", b"/", b"@", b"\0", b""):
            raise Refused(f"chat that looks like a command: {text[:20]!r}")


def newer(a, b):
    """Sequence numbers wrap around at 65536."""
    return 0 < (a - b) & 0xFFFF < 0x8000


def packet(kind, body=b"", sync=0):
    size = (4 + len(body) + 3) // 4
    return struct.pack("<HH", kind | size << 9, sync) + body.ljust(size * 4 - 4, b"\0")


def dial(host, port, timeout):
    """A TCP connection with small segments: the way to the live servers loses packets over about 1330 bytes."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_MAXSEG, 1200)
        sock.settimeout(timeout)
        sock.connect((host, port))
    except OSError:
        sock.close()
        raise
    return sock


class Lobby:
    """The login, character selection and hand-off to the game server."""

    def __init__(self, host, client_version):
        self.host, self.version = host, client_version
        self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self.tls.minimum_version = ssl.TLSVersion.TLSv1_3
        # The server's certificate is self-signed; the game loader doesn't check it either.
        self.tls.check_hostname, self.tls.verify_mode = False, ssl.CERT_NONE

    def _connect(self, port):
        return self.tls.wrap_socket(dial(self.host, port, 15), server_hostname=self.host)

    @staticmethod
    def _read(sock, size):
        data = b""
        while len(data) < size:
            part = sock.recv(size - len(data))
            if not part:
                raise LoginError("the lobby closed the connection")
            data += part
        return data

    def _view_reply(self, sock, wanted):
        while True:
            head = self._read(sock, 4)
            data = head + self._read(sock, struct.unpack("<I", head)[0] - 4)
            if data[8] == 0x04:
                raise LoginError(f"the lobby refused: error {struct.unpack_from('<I', data, 32)[0]}")
            if data[8] == wanted:
                return data

    def login(self, user, password, char_name):
        with self._connect(54231) as sock:
            sock.sendall(json.dumps({"username": user, "password": password, "otp": 0, "new_password": "",
                                     "version": [3, 0, 0], "command": 0x10}).encode())
            answer = json.loads(sock.recv(8192).decode())
        if answer.get("result") != 1:
            raise LoginError(f"login refused: result {answer.get('result')}")
        account, session = answer["account_id"], bytes(answer["session_hash"])

        def view(command, size, *fields):
            data = bytearray(size)
            struct.pack_into("<I4sI", data, 0, size, b"IXFF", command)
            data[12:28] = session
            for at, value in fields:
                data[at:at + len(value)] = value
            return data

        def data_message(command):
            message = bytearray(28)
            message[0] = command
            struct.pack_into("<I", message, 1, account)
            message[12:28] = session
            return message

        with self._connect(54230) as data, self._connect(54001) as lobby:
            data.sendall(data_message(0xFE))
            data.sendall(data_message(0xA1))
            lobby.sendall(view(0x26, 152, (116, self.version.encode()[:10])))
            counter = struct.unpack_from("<I", self._view_reply(lobby, 0x05), 0x1C)[0]
            lobby.sendall(view(0x1F, 44))
            time.sleep(0.5)
            data.sendall(data_message(0xA1))
            chars = self._view_reply(lobby, 0x20)
            for at in range(32, len(chars) - 139, 140):
                name = chars[at + 12:at + 28].split(b"\0")[0].decode("latin-1")
                if name == char_name:
                    char_id = struct.unpack_from("<I", chars, at)[0]
                    break
            else:
                raise LoginError(f"no character called {char_name} on this account")
            lobby.sendall(view(0x07, 88, (28, struct.pack("<I", char_id)), (36, char_name.encode())))
            time.sleep(1.5)
            data.sendall(bytes([0xA2]) + bytes(24))
            hand_off = self._view_reply(lobby, 0x0B)
        ip = socket.inet_ntoa(hand_off[0x38:0x3C])
        port = struct.unpack_from("<H", hand_off, 0x3C)[0]
        return char_id, (ip, port), (session, counter)


class Connection:
    """The scrambled UDP conversation with the game server.

    The server only speaks when spoken to: each datagram we send is answered with one of its own.
    """

    vendors = frozenset()  # the only entities it may talk to
    friends = frozenset()  # character numbers of the AI players, the only ones it may trade with
    asked_by = trading_with = None
    prices = ()                         # what a shopkeeper may ask, nobody else has a bazaar
    bids = {}                           # item -> what it may pay for one on the auction house
    heals = False                       # healers may have the server move them to who asked for one

    def _watch_trade(self, kind, part):
        """Who the server says the current trade is with."""
        if kind == 0x021:
            self.asked_by = struct.unpack_from("<I", part, 4)[0]
        elif kind == 0x022:
            who, state = struct.unpack_from("<II", part, 4)
            if state == 0:
                self.trading_with = who
            elif state not in (2, 3):
                self.trading_with = self.asked_by = None
        elif kind in (0x00A, 0x00B):
            self.trading_with = self.asked_by = None

    def __init__(self, tables, char_id, address, session, on_packet):
        self.tables, self.char_id, self.address, self.on_packet = tables, char_id, address, on_packet
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setblocking(False)
        self.key16, self.first_counter = hashlib.md5(session[0]).digest(), session[1]
        self.counter = None  # found from the first reply
        self.cipher = None
        self.closed = False
        self.last_heard = time.monotonic()
        self._start_zone()

    def _start_zone(self):
        self.seq = 0
        self.server_seq = 0
        self.waiting = []  # packets the server hasn't confirmed yet
        self.entered = False
        self.busy = True

    def _set_counter(self, counter):
        self.counter = counter
        self.cipher = Blowfish(self.tables, self.key16 + struct.pack("<I", counter & 0xFFFFFFFF))

    def enter_zone(self):
        """The first, unscrambled packet of every zone."""
        self.seq += 1
        self.asked = time.monotonic()
        body = bytearray(88)
        struct.pack_into("<I", body, 0x0C - 4, self.char_id)
        data = bytearray(packet(0x00A, bytes(body), self.seq))
        data[4] = sum(data[8:]) & 0xFF
        self._transmit(bytes(data) + hashlib.md5(data).digest())

    def _transmit(self, payload):
        head = struct.pack("<HHIII", self.seq, self.server_seq, 0, int(time.time()), 0).ljust(HEADER, b"\0")
        self.sock.sendto(head + payload, self.address)

    def send(self, kind, body=b""):
        """Queues a packet for the next flush."""
        check_allowed(kind, body, self.char_id, self.vendors, self.friends, self.asked_by, self.trading_with, self.prices, self.heals, self.bids)
        self.waiting.append([None, packet(kind, body)])

    def flush(self):
        """Sends everything waiting, and tells the server what we've received."""
        if not self.entered:
            if time.monotonic() - self.asked > 1.5:
                self.enter_zone()  # the reply got lost
            return
        self.seq = (self.seq + 1) & 0xFFFF
        payload = b""
        for item in self.waiting:
            if len(payload) + len(item[1]) > 1100:
                break
            if item[0] is None:
                item[0] = self.seq
            payload += item[1][:2] + struct.pack("<H", item[0]) + item[1][4:]
        encoded, bits = huffman_encode(self.tables, payload)
        encoded += struct.pack("<I", bits)
        self._transmit(self.cipher.encrypt(encoded + hashlib.md5(encoded).digest()))

    def _unscramble(self, data):
        def attempt(cipher):
            plain = cipher.decrypt(data)
            return plain[:-16] if hashlib.md5(plain[:-16]).digest() == plain[-16:] else None

        if self.cipher:
            return attempt(self.cipher)
        # The lobby steps the key's counter a few times on the way here
        for counter in range(self.first_counter, self.first_counter + 32):
            plain = attempt(Blowfish(self.tables, self.key16 + struct.pack("<I", counter & 0xFFFFFFFF)))
            if plain:
                self._set_counter(counter)
                return plain
        raise LoginError("couldn't read the game server's reply: the key doesn't match")

    def receive(self):
        """Reads everything that has arrived. Returns how many datagrams it was."""
        count = 0
        while True:
            try:
                data = self.sock.recv(4096)
            except BlockingIOError:
                return count
            if len(data) <= HEADER + 20:
                continue
            server_seq, confirmed = struct.unpack_from("<HH", data)
            plain = self._unscramble(data[HEADER:])
            if plain is None:
                log.debug("dropped a datagram that doesn't match the current key")
                continue
            count += 1
            self.last_heard = time.monotonic()
            self.waiting = [i for i in self.waiting if i[0] is None or newer(i[0], confirmed)]
            if not newer(server_seq, self.server_seq):
                continue  # a repeat
            self.server_seq = server_seq
            self.busy = len(data) > 900
            body = huffman_decode(self.tables, plain[:-4], struct.unpack("<I", plain[-4:])[0])
            at = 0
            while at + 4 <= len(body):
                size = (body[at + 1] >> 1) * 4
                if not size or at + size > len(body):
                    break
                kind = struct.unpack_from("<H", body, at)[0] & 0x1FF
                part = body[at:at + size]
                at += size
                if kind == 0x00A:
                    self.entered = True
                if kind == 0x00B:
                    self._leave_zone(part)
                    return count
                self._watch_trade(kind, part)
                self.on_packet(kind, part)

    def _leave_zone(self, part):
        state = part[4]
        self.on_packet(0x00B, part)
        if state == 1:
            self.closed = True
            return
        ip, port = struct.unpack_from("<II", part, 8)
        if ip:
            self.address = (socket.inet_ntoa(struct.pack("<I", ip)), port & 0xFFFF)
        self._set_counter(self.counter + 2)
        self._start_zone()
        self.enter_zone()
