"""
eSSL / ZKTeco ADMS ("Cloud Server" / push) protocol helpers.

Device -> BeeProton PeopleDesk requests:
  GET  /iclock/cdata?SN=XXX&options=all     handshake, we reply with options
  POST /iclock/cdata?SN=XXX&table=ATTLOG    body lines:
       PIN<TAB>YYYY-MM-DD HH:MM:SS<TAB>Status<TAB>Verify<TAB>WorkCode...
       Status: 0 Check-In, 1 Check-Out, 2 Break-Out, 3 Break-In, 4 OT-In, 5 OT-Out
  POST /iclock/cdata?SN=XXX&table=OPERLOG   (user/operation logs - ignored)
  GET  /iclock/getrequest?SN=XXX            asks for commands, we reply "OK"
  POST /iclock/devicecmd?SN=XXX             command results, reply "OK"
"""


def handshake_response(serial):
    return "\n".join([
        f"GET OPTION FROM: {serial}",
        "ATTLOGStamp=None",
        "OPERLOGStamp=9999",
        "ATTPHOTOStamp=None",
        "ErrorDelay=30",
        "Delay=10",
        "TransTimes=00:00;14:05",
        "TransInterval=1",
        "TransFlag=TransData AttLog",
        "Realtime=1",
        "Encrypt=None",
        "",
    ])


def parse_attlog(body, serial):
    records = []
    for line in body.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split("\t")
        if len(parts) < 2:
            parts = line.split()
            if len(parts) >= 3:
                parts = [parts[0], f"{parts[1]} {parts[2]}"] + parts[3:]
        if len(parts) < 2:
            continue
        status = parts[2].strip() if len(parts) > 2 else ""
        direction = {"0": "IN", "1": "OUT", "3": "IN", "2": "OUT", "4": "IN", "5": "OUT"}.get(status, "")
        records.append({
            "code": parts[0].strip(),
            "time": parts[1].strip(),
            "direction": direction,
            "serial": serial,
            "raw": line,
        })
    return records
