"""Pure Reolink read batches and allowlisted response projections for channel 0."""
from calendar import monthrange
from datetime import UTC, datetime, timedelta
import math
import re

_BATCHES = {
    'list_cameras': ('GetDevInfo',),
    'device_info': ('GetDevInfo', 'GetUser'),
    'stream_settings': ('GetEnc',),
    'stream_capabilities': ('GetEnc',),
    'time_settings': ('GetTime', 'GetNtp'),
    'day_night_state': ('GetIsp', 'GetIrLights', 'GetWhiteLed'),
    'detection_state': ('GetMdState', 'GetAiState'),
    'performance': ('GetPerformance',),
}
_CHANNEL = {'GetEnc', 'GetIsp', 'GetIrLights', 'GetWhiteLed', 'GetMdState', 'GetAiState'}


def commands(tool):
    if not isinstance(tool, str) or tool not in _BATCHES:
        raise ValueError('unsupported tool')
    return [dict(cmd=cmd, action=int(cmd == 'GetEnc'),
                 param={'channel': 0} if cmd in _CHANNEL else {}) for cmd in _BATCHES[tool]]


def _obj(value):
    return value if isinstance(value, dict) else {}


def _items(value):
    return value if isinstance(value, list) else []


def _field(value):
    if isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9 .()+_-]{0,63}', value):
        return value
    return None


def _integer(value, low=0, high=2**31-1):
    return value if type(value) is int and low <= value <= high else None


def _flag(value):
    return bool(value) if _integer(value, 0, 1) is not None else None


def _channel(value):
    data = _obj(value)
    return data if _integer(data.get('channel', 0)) == 0 else {}


def _choice(value, options):
    return value if value in options else None


_STREAMS = ('mainStream', 'subStream', 'extStream', 'thirdStream')
_SIZE = re.compile(r'([1-9][0-9]{0,4})[x*]([1-9][0-9]{0,4})')
_MODES = ('CBR', 'VBR', 'cbr', 'vbr')
_CODECS = ('h264', 'h265', 'H264', 'H265', 'mjpeg', 'MJPEG')


def _allowed(value, choices=None):
    def valid(item):
        return _choice(item, choices) if choices else _integer(item, 1)

    if isinstance(value, list):
        return [item for item in value if valid(item) is not None] or None
    if isinstance(value, dict) and not choices:
        low, high = valid(value.get('min')), valid(value.get('max'))
        if low and high and low <= high:
            return dict(min=low, max=high)
    return valid(value)


def _stream(data, ranges):
    width = _integer(data.get('width'), 1)
    height = _integer(data.get('height'), 1)
    size = data.get('size')
    if not width and not height and isinstance(size, str):
        match = _SIZE.fullmatch(size)
        if match:
            width, height = map(int, match.groups())
    if ranges:
        result = dict(width=width, height=height, fps=_allowed(data.get('frameRate')),
                    bitrate_kbps=_allowed(data.get('bitRate')),
                    bitrate_mode=_allowed(data.get('bitRateMode'), _MODES),
                    keyframe_interval_gop=_allowed(data.get('gop')),
                    codec=_allowed(data.get('vType'), _CODECS))
        if isinstance(size, list):
            result['resolutions'] = [s.replace('*', 'x') for s in size
                                     if isinstance(s, str) and _SIZE.fullmatch(s)] or None
        return result
    return dict(width=width, height=height, fps=_integer(data.get('frameRate'), 1),
                bitrate_kbps=_integer(data.get('bitRate'), 1),
                bitrate_mode=_choice(data.get('bitRateMode'), _MODES),
                keyframe_interval_gop=_integer(data.get('gop'), 1),
                codec=_choice(data.get('vType'), _CODECS))


def _streams(enc, ranges=False):
    return {key: _stream(enc[key], ranges) for key in _STREAMS if _obj(enc.get(key))}


def _transition(year, dst, prefix):
    month, week, weekday, hour, minute, second = (
        _integer(dst.get(prefix + k), 0, 59)
        for k in ('Mon', 'Week', 'Weekday', 'Hour', 'Min', 'Sec'))
    if not 1 <= week <= 5 or not 0 <= weekday <= 6:
        raise ValueError
    first, days = monthrange(year, month)
    # Reolink Sunday is zero; week five means the last occurrence.
    day = 1 + (weekday - 1 - first) % 7 + 7 * (week - 1)
    if day > days:
        day -= 7
    return datetime(year, month, day, hour, minute, second)


def _utc_offset(clock, zone, dst):
    if zone is None:
        return None
    enabled = _flag(dst.get('enable'))
    if enabled is False:
        return -zone
    if not enabled or not clock:
        return None
    try:
        start = _transition(clock.year, dst, 'start')
        end = _transition(clock.year, dst, 'end')
        shift = timedelta(hours=_integer(dst.get('offset'), 1, 2))
        # Neither nonexistent nor repeated local times identify a unique instant.
        if start == end or start <= clock < start + shift or end - shift <= clock < end:
            return None
    except (TypeError, ValueError, OverflowError):
        return None
    active = start <= clock < end if start < end else clock >= start or clock < end
    return -zone + (int(shift.total_seconds()) if active else 0)


def _time(data, ntp, midpoint):
    fields = _obj(data.get('Time'))
    try:
        clock = datetime(*(_integer(fields.get(k), 0, 9999)
                           for k in ('year', 'mon', 'day', 'hour', 'min', 'sec')))
    except (TypeError, ValueError):
        clock = None
    zone = _integer(fields.get('timeZone'), -50400, 43200)
    dst = _obj(data.get('Dst'))
    # Reolink expresses the base zone as seconds west of UTC.
    east = _utc_offset(clock, zone, dst)
    delta = None
    if clock and east is not None and type(midpoint) in (int, float) and math.isfinite(midpoint):
        delta = round(clock.replace(tzinfo=UTC).timestamp() - east - midpoint, 3)
    server = ntp.get('server')
    label = r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?'
    if not (isinstance(server, str) and len(server) <= 253
            and re.fullmatch(rf'(?:{label}\.)+[A-Za-z]{{2,63}}', server)):
        server = None
    return dict(camera_time=clock.isoformat() if clock else None, utc_offset_seconds=east,
                offset_seconds=delta, ntp_enabled=_flag(ntp.get('enable')),
                ntp_server=server, ntp_synced=None)


def decode(tool, rows, user, midpoint_epoch):
    """Use only unique successful responses from this tool's batch."""
    responses = {}
    for request in commands(tool):
        cmd = request['cmd']
        matches = [r for r in _items(rows) if _obj(r).get('cmd') == cmd]
        if len(matches) == 1 and type(matches[0].get('code')) is int and matches[0]['code'] == 0:
            responses[cmd] = matches[0]

    def value(cmd):
        return _obj(responses.get(cmd, {}).get('value'))

    if tool in ('list_cameras', 'device_info'):
        dev = _obj(value('GetDevInfo').get('DevInfo'))
        result = dict(manufacturer='Reolink' if dev else None, model=_field(dev.get('model')))
        if tool == 'device_info':
            levels = [r.get('level') for r in _items(value('GetUser').get('User'))
                      if user and _obj(r).get('userName') == user]
            role = levels[0] if len(levels) == 1 else None
            result.update(hardware_version=_field(dev.get('hardVer')),
                          firmware=_field(dev.get('firmVer')), uptime_seconds=None,
                          account_role=role if role in ('admin', 'guest', 'user') else None)
        return result
    if tool == 'performance':
        stats = _obj(value('GetPerformance').get('Performance'))
        return dict(cpu_percent=_integer(stats.get('cpuUsed'), 0, 100), encoder_percent=None)
    if tool == 'detection_state':
        raw = _channel(value('GetAiState'))
        ai = {}
        for key in ('people', 'vehicle', 'face', 'dog_cat', 'animal', 'pet', 'package'):
            if key not in raw:
                continue
            state = raw[key]
            if isinstance(state, dict):
                state = state.get('alarm_state') if _flag(state.get('support')) else None
            ai[key] = _flag(state)
        return dict(motion=_flag(_channel(value('GetMdState')).get('state')), ai=ai or None)
    if tool == 'day_night_state':
        isp = _channel(value('GetIsp').get('Isp'))
        ir = _channel(value('GetIrLights').get('IrLights'))
        led = _channel(value('GetWhiteLed').get('WhiteLed'))
        return dict(day_night_mode=_choice(isp.get('dayNight'), ('Auto', 'Color', 'Black&White')),
                    infrared_mode=_choice(ir.get('state'), ('On', 'Auto', 'Off')),
                    spotlight_on=_flag(led.get('state')))
    if tool == 'stream_settings':
        enc = _channel(value('GetEnc').get('Enc'))
        return dict(streams=_streams(enc) or None)
    if tool == 'stream_capabilities':
        raw = _obj(responses.get('GetEnc', {}).get('range')).get('Enc')
        profiles = []
        for item in raw if isinstance(raw, list) else [raw]:
            enc = _channel(item)
            mask = _integer(enc.get('chnBit', 1), 0, 0xffffffff)
            if mask and mask & 1 and (profile := _streams(enc, ranges=True)):
                profiles.append(profile)
        return dict(profiles=profiles or None)
    return _time(value('GetTime'), _obj(value('GetNtp').get('Ntp')), midpoint_epoch)
