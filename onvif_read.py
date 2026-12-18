"""Fixed ONVIF reads for one broker-selected host; stateless WS-Security."""
import base64
from datetime import UTC, datetime
import hashlib
import http.client
import os
import re
import socket
import threading
import time
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

_BUDGET = 20.0
_WSS = 'http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-'
_DEVICE = ('/onvif/device_service', 'http://www.onvif.org/ver10/device/wsdl')
_MEDIA = ('/onvif/media_service', 'http://www.onvif.org/ver10/media/wsdl')
_ACTIONS = {
    'GetDeviceInformation': _DEVICE, 'GetUsers': _DEVICE,
    'GetSystemDateAndTime': _DEVICE, 'GetNTP': _DEVICE,
    'GetVideoSources': _MEDIA,
    'GetImagingSettings': ('/onvif/imaging_service', 'http://www.onvif.org/ver20/imaging/wsdl'),
    'GetProfiles': _MEDIA, 'GetVideoEncoderConfigurationOptions': _MEDIA,
}
_CODECS = ('H264', 'H265', 'MPEG4', 'JPEG')


def _request(user, password, namespace, action, source):
    parameter = f'<VideoSourceToken>{escape(source)}</VideoSourceToken>' if source else ''
    nonce = os.urandom(20)
    created = datetime.now(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')
    digest = hashlib.sha1(nonce + created.encode() + password.encode()).digest()
    return (
        f'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
        f'xmlns:w="{_WSS}wssecurity-secext-1.0.xsd" xmlns:u="{_WSS}wssecurity-utility-1.0.xsd">'
        '<s:Header><w:Security s:mustUnderstand="1"><w:UsernameToken>'
        f'<w:Username>{escape(user)}</w:Username>'
        f'<w:Password Type="{_WSS}username-token-profile-1.0#PasswordDigest">'
        f'{base64.b64encode(digest).decode()}</w:Password>'
        f'<w:Nonce EncodingType="{_WSS}soap-message-security-1.0#Base64Binary">'
        f'{base64.b64encode(nonce).decode()}</w:Nonce>'
        f'<u:Created>{created}</u:Created></w:UsernameToken></w:Security></s:Header>'
        f'<s:Body><{action} xmlns="{namespace}">{parameter}</{action}></s:Body></s:Envelope>').encode()


def _text(node, path):
    return node.findtext('{*}' + path.replace('/', '/{*}'), '').strip()


def _number(node, path):
    value = _text(node, path)
    return int(value) if re.fullmatch('[0-9]{1,7}', value) else None


def _stream(config):
    codec = _text(config, 'Encoding')
    mode = _text(config, 'RateControl/BitrateMode')
    return dict(codec=codec if codec in _CODECS else None,
                width=_number(config, 'Resolution/Width'), height=_number(config, 'Resolution/Height'),
                fps=_number(config, 'RateControl/FrameRateLimit'),
                bitrate_kbps=_number(config, 'RateControl/BitrateLimit'),
                bitrate_mode=mode if mode in ('CBR', 'VBR') else None,
                keyframe_interval=_number(config, codec + '/GovLength') if codec in _CODECS else None)


def _options(reply):
    codecs = []
    for codec in _CODECS:
        entries = reply.findall('{*}Options//{*}' + codec)
        if not entries:
            continue
        resolutions = set()
        ranges = {}
        for entry in entries:
            for size in entry.findall('{*}ResolutionsAvailable'):
                pair = (_number(size, 'Width'), _number(size, 'Height'))
                if None not in pair:
                    resolutions.add(pair)
            for key in ('FrameRateRange', 'BitrateRange', 'GovLengthRange'):
                low, high = (_number(entry, key + suffix) for suffix in ('/Min', '/Max'))
                if low is not None and high is not None and low <= high:
                    ranges[key] = [low, high]
        codecs.append(dict(codec=codec, resolutions=list(map(list, sorted(resolutions))) or None,
                           fps=ranges.get('FrameRateRange'), bitrate_kbps=ranges.get('BitrateRange'),
                           keyframe_interval=ranges.get('GovLengthRange'), bitrate_mode=None))
    return dict(codecs=codecs or None)


def _clock(get, safe):
    start = time.time()
    reply = get('GetSystemDateAndTime')
    midpoint = (start + time.time()) / 2
    prefix = 'SystemDateAndTime/'
    mode = _text(reply, prefix + 'DateTimeType')
    zone = safe(_text(reply, prefix + 'TimeZone/TZ'), zone=True)
    parts = ('Date/Year', 'Date/Month', 'Date/Day', 'Time/Hour', 'Time/Minute', 'Time/Second')
    try:
        utc = datetime(*(_number(reply, prefix + 'UTCDateTime/' + p) for p in parts), tzinfo=UTC)
    except (TypeError, ValueError):
        utc = None
    ntp = get('GetNTP')
    source = _text(ntp, 'NTPInformation/FromDHCP')
    field = 'NTPFromDHCP' if source in ('true', '1') else 'NTPManual'
    server = safe(_text(ntp, 'NTPInformation/' + field + '/DNSname'))
    return dict(camera_utc=utc.isoformat() if utc else None, timezone=zone, ntp_server=server,
                offset_seconds=round(utc.timestamp() - midpoint, 3) if utc else None,
                sync_mode=mode if mode in ('NTP', 'Manual') else None, sync_status=None)


def read(tool, host, user, password):
    if not isinstance(host, str) or not re.fullmatch('[A-Za-z0-9][A-Za-z0-9.-]{0,252}', host):
        raise ValueError('Invalid host')
    deadline = time.monotonic() + _BUDGET

    def get(action, source=None):
        # Socket timeouts alone cannot bound DNS or a trickling HTTP reply.
        if time.monotonic() >= deadline:
            return ET.Element('Unavailable')
        result = ET.Element('Unavailable')
        transport = None

        def perform():
            nonlocal result, transport
            try:
                conn = http.client.HTTPConnection(host, 80, timeout=4)
                try:
                    conn.connect()
                    transport = conn.sock
                    if time.monotonic() < deadline:
                        result = exchange(conn, action, source)
                finally:
                    conn.close()
            except Exception:
                # Never expose a network exception or raw XML via thread stderr.
                pass

        worker = threading.Thread(target=perform, daemon=True)
        worker.start()
        worker.join(max(0, deadline - time.monotonic()))
        if worker.is_alive() and transport is not None:
            try:
                transport.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        return result

    def exchange(conn, action, source):
        path, namespace = _ACTIONS[action]
        body = _request(user, password, namespace, action, source)
        headers = {'Content-Type': f'application/soap+xml; charset=utf-8; action="{namespace}/{action}"'}
        conn.request('POST', path, body, headers)
        response = conn.getresponse()
        if response.status != 200:
            return ET.Element('Unavailable')
        raw = response.read(262145)
        if len(raw) > 262144 or b'<!' in raw or b'\x00' in raw:
            return ET.Element('Unavailable')
        result = ET.fromstring(raw.decode('utf-8')).find('{*}Body/{*}' + action + 'Response')
        return result if result is not None else ET.Element('Unavailable')

    def safe(value, zone=False):
        pattern = r'[A-Za-z0-9.,_+/-]{1,64}' if zone else r'[A-Za-z0-9 ._()+/-]{1,64}'
        if (re.fullmatch(pattern, value)
                and not re.search(r'\d+(?:\.\d+){3}|[a-fA-F0-9]{16,}', value)
                and not any(x.casefold() in value.casefold() for x in (host, user, password) if x)):
            return value
        return None

    if tool in ('list_cameras', 'device_info'):
        info = get('GetDeviceInformation')
        data = dict(manufacturer=safe(_text(info, 'Manufacturer')), model=safe(_text(info, 'Model')))
        if tool == 'list_cameras':
            return dict(data, interface='onvif' if info.tag != 'Unavailable' else None)
        roles = [_text(row, 'UserLevel') for row in get('GetUsers').findall('{*}User')
                 if row.findtext('{*}Username') == user]
        role = roles[0] if len(roles) == 1 and roles[0] in ('Administrator', 'Operator', 'User', 'Anonymous', 'Extended') else None
        # HardwareId is not a hardware revision and may uniquely identify a unit.
        return dict(data, firmware=safe(_text(info, 'FirmwareVersion')), account_role=role,
                    hardware_version=safe(_text(info, 'HardwareVersion')), uptime_seconds=None)
    if tool == 'stream_settings':
        configs = get('GetProfiles').findall('{*}Profiles/{*}VideoEncoderConfiguration')
        return dict(streams=[_stream(config) for config in configs] or None)
    if tool == 'stream_capabilities':
        return _options(get('GetVideoEncoderConfigurationOptions'))
    if tool == 'time_settings':
        return _clock(get, safe)
    if tool == 'day_night_state':
        video = get('GetVideoSources').find('{*}VideoSources')
        source = video.get('token', '') if video is not None else ''
        mode = None
        if re.fullmatch('[A-Za-z0-9_.:-]{1,64}', source):
            mode = _text(get('GetImagingSettings', source), 'ImagingSettings/IrCutFilter')
        return dict(ir_cut_filter=mode if mode in ('AUTO', 'ON', 'OFF') else None,
                    day_night=None, spotlight=None)
    # No passive measurement of current events or utilization in these services.
    if tool == 'detection_state':
        return dict(motion=None, ai=None)
    if tool == 'performance':
        return dict(processor_load=None, encoder_load=None)
    raise ValueError('Unsupported read')
