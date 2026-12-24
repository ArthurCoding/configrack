import socket
import threading
import time

from app import soc

PEER = "127.0.0.1"
WAN = {PEER: "igb0"}
V4 = "4,,,101,igb0,match,pass,in,4,0x0,,64,42,0,DF,6,tcp,60,198.51.100.2,192.0.2.5,34567,443,0,S"
V6 = "4,,,102,igb0,match,block,in,6,0x00,0,64,UDP,17,48,2001:db8::1,2001:db8::2,23456,53,8"


def test_parser_handles_both_envelopes_and_filters():
    v4 = ("<134>Nov 25 10:00:00 filterlog: " + V4).encode()
    v6 = ("<134>1 2026-11-25T10:00:00Z fw filterlog 12 - - " + V6).encode()
    assert soc.parse(v4, PEER, WAN)["dport"] == 443
    assert soc.parse(v6, PEER, WAN)["src"] == "2001:db8::1"
    for packet in (v4.replace(b",in,", b",out,"), v4.replace(b"igb0", b"lan0"), v4[:-18], b"invalid"):
        assert soc.parse(packet, PEER, WAN) is None
    assert soc.parse(v4, "192.0.2.8", WAN) is None


def test_udp_history_filter_and_access(anon, login, monkeypatch):
    monkeypatch.setenv("PFSENSE_SOURCES", "127.0.0.1=igb0")
    assert anon.get("/soc/events").status_code == 401
    login(anon, "leitor")
    stop = threading.Event()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
        receiver.bind((PEER, 0))
        thread = threading.Thread(target=soc.collect, args=(receiver, WAN, 1, stop.is_set))
        thread.start()
        try:
            for event in (V4, V6):
                sender.sendto(("Nov 25 10:00:00 filterlog: " + event).encode(), receiver.getsockname())
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                data = anon.get("/soc/events").json()
                if len(data["events"]) == 2:
                    break
                time.sleep(0.05)
            assert data["repeated_blocks"] == []
            assert len(data["events"]) == 2 and data["sources"][0]["last_event"]
            rows = anon.get("/soc/events", params={"ip": "192.0.2.5", "action": "pass"}).json()["events"]
            assert len(rows) == 1 and rows[0]["sport"] == 34567
            assert not anon.get("/soc/events", params={"ip": "192.0.2.5", "action": "block"}).json()["events"]
            assert anon.get("/soc/events?ip=invalid").status_code == 422
        finally:
            stop.set()
            thread.join(3)


def test_repeated_blocks_keep_raw_events_and_separate_services_windows_and_wans():
    block = dict(action="block", src="198.51.100.1", dst="192.0.2.2", protocol=6,
                 dport=443, interface="igb0", firewall="192.0.2.1", received="2026-11-25T10:00:01+00:00")
    events = [block, dict(block, src="198.51.100.209", received="2026-11-25T10:04:59+00:00"),
              dict(block, action="pass"), dict(block, dport=22), dict(block, protocol=17),
              dict(block, interface="igb1"), dict(block, received="2026-11-25T10:05:00+00:00"),
              dict(block, src="2001:db8::1"), dict(block, src="2001:db8::2")]
    result = soc.repeated_blocks(events)
    assert [(g["network"], g["count"]) for g in result] == [("198.51.100.0/24", 2), ("2001:db8::/64", 2)]
    assert result[0]["first"] == block["received"] and result[0]["last"] == events[1]["received"]
    assert len(events) == 9 and "count" not in block
