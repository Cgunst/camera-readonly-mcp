"""Offline synthetic protocol examples; no transport or credentials."""
import unittest

import reolink_read as api


def row(cmd, **value):
    return dict(cmd=cmd, code=0, value=value)


class Reads(unittest.TestCase):
    def test_fixed_batches(self):
        expected = {
            'list_cameras': ['GetDevInfo'],
            'device_info': ['GetDevInfo', 'GetUser'],
            'stream_settings': ['GetEnc'],
            'stream_capabilities': ['GetEnc'],
            'time_settings': ['GetTime', 'GetNtp'],
            'day_night_state': ['GetIsp', 'GetIrLights', 'GetWhiteLed'],
            'detection_state': ['GetMdState', 'GetAiState'],
            'performance': ['GetPerformance'],
        }
        host = {'GetDevInfo', 'GetUser', 'GetTime', 'GetNtp', 'GetPerformance'}
        for tool, names in expected.items():
            batch = [dict(cmd=n, action=int(n == 'GetEnc'),
                          param={} if n in host else {'channel': 0}) for n in names]
            self.assertEqual(api.commands(tool), batch)
        with self.assertRaises(ValueError):
            api.commands('other')

    def test_device_projection(self):
        rows = [row('GetUser', User=[dict(userName='a', level='admin'),
                                     dict(userName='b', level='guest')]),
                row('GetDevInfo', DevInfo=dict(extra='discard'))]
        result = api.decode('list_cameras', rows, 'b', 0)
        self.assertEqual(result, dict(manufacturer='Reolink', model=None))
        self.assertEqual(api.decode('device_info', rows, 'b', 0),
                         dict(**result, hardware_version=None, firmware=None,
                              uptime_seconds=None, account_role='guest'))
        self.assertIsNone(api.decode('device_info', rows, 'c', 0)['account_role'])
        rows[0]['code'] = 1
        self.assertIsNone(api.decode('device_info', rows, 'a', 0)['account_role'])
        with self.assertRaises(ValueError):
            api.decode('other', [], '', 0)

    def test_cpu_only(self):
        sample = row('GetPerformance', Performance=dict(cpuUsed=23, media=81))
        self.assertEqual(api.decode('performance', [sample], '', 0),
                         dict(cpu_percent=23, encoder_percent=None))
        for bad in (True, 101, -1, {}, '23'):
            sample['value']['Performance']['cpuUsed'] = bad
            self.assertIsNone(api.decode('performance', [sample], '', 0)['cpu_percent'])

    def test_detection_support(self):
        rows = [row('GetMdState', state=0),
                row('GetAiState', people=dict(support=1, alarm_state=1), vehicle=0,
                    face=dict(support=0, alarm_state=0), extra=1)]
        self.assertEqual(api.decode('detection_state', rows, '', 0),
                         dict(motion=False, ai=dict(people=True, vehicle=False, face=None)))
        rows[1]['value']['channel'] = 1
        self.assertIsNone(api.decode('detection_state', rows, '', 0)['ai'])

    def test_modes_not_inferred_states(self):
        rows = [row('GetIsp', Isp=dict(dayNight='Auto')),
                row('GetIrLights', IrLights=dict(state='Off')),
                row('GetWhiteLed', WhiteLed=dict(state=0, mode=2))]
        self.assertEqual(api.decode('day_night_state', rows, '', 0),
                         dict(day_night_mode='Auto', infrared_mode='Off', spotlight_on=False))

    def test_stream_settings(self):
        main = dict(width=1920, height=1080, frameRate=20, bitRate=4096,
                    bitRateMode='CBR', gop=2, vType='h265')
        sample = row('GetEnc', Enc=dict(mainStream=main, subStream=dict(size='640*360'),
                                        thirdStream=dict(vType='h264'), extraStream=main))
        result = api.decode('stream_settings', [sample], '', 0)
        self.assertIn('streams', result)
        streams = result['streams']
        self.assertEqual(set(streams), {'mainStream', 'subStream', 'thirdStream'})
        self.assertEqual(streams['mainStream'], dict(width=1920, height=1080, fps=20,
                         bitrate_kbps=4096, bitrate_mode='CBR', keyframe_interval_gop=2,
                         codec='h265'))
        self.assertEqual(streams['subStream']['height'], 360)
        self.assertIsNone(streams['thirdStream']['bitrate_mode'])

    def test_ranges_keep_profiles_separate(self):
        profile = dict(width=1280, height=720, bitRate=[512, 1024], frameRate=[15, 30],
                       gop=dict(min=1, max=4, extra=9), vType=['h264', 'discard'],
                       bitRateMode=['CBR', 'VBR'])
        sample = row('GetEnc', Enc=dict(mainStream=dict(bitRate=2048)))
        sample['range'] = dict(Enc=[dict(chnBit=1, mainStream=profile),
                                    dict(chnBit=2, subStream=profile),
                                    dict(extStream=dict(frameRate=[10]))])
        result = api.decode('stream_capabilities', [sample], '', 0)
        self.assertIn('profiles', result)
        first, second = result['profiles']
        self.assertEqual(first['mainStream'], dict(width=1280, height=720, fps=[15, 30],
                         bitrate_kbps=[512, 1024], bitrate_mode=['CBR', 'VBR'],
                         keyframe_interval_gop=dict(min=1, max=4), codec=['h264']))
        self.assertEqual(second['extStream']['fps'], [10])
        del sample['range']
        self.assertIsNone(api.decode('stream_capabilities', [sample], '', 0)['profiles'])

    def test_clock_sign_and_sync_unknown(self):
        clock = dict(year=1970, mon=1, day=1, hour=0, min=0, sec=1, timeZone=3600)
        rows = [row('GetTime', Time=clock, Dst=dict(enable=0)),
                row('GetNtp', Ntp=dict(enable=1, server='time.example.org'))]
        self.assertEqual(api.decode('time_settings', rows, '', 3600.25),
                         dict(camera_time='1970-01-01T00:00:01', utc_offset_seconds=-3600,
                              offset_seconds=0.75, ntp_enabled=True, ntp_synced=None,
                              ntp_server='time.example.org'))
        rows[1]['value']['Ntp']['server'] = 'invalid/path'
        clock['mon'] = 13
        result = api.decode('time_settings', rows, '', 0)
        for key in ('camera_time', 'offset_seconds', 'ntp_server'):
            self.assertIsNone(result[key])

    def test_dst_applies_only_with_unambiguous_rules(self):
        clock = dict(year=2024, mon=7, day=1, hour=1, min=0, sec=0, timeZone=21600)
        dst = dict(enable=1, offset=1, startMon=3, startWeek=2, startWeekday=0,
                   startHour=2, startMin=0, startSec=0, endMon=11, endWeek=1,
                   endWeekday=0, endHour=2, endMin=0, endSec=0)
        rows = [row('GetTime', Time=clock, Dst=dst)]
        self.assertEqual(api.decode('time_settings', rows, '', 0)['utc_offset_seconds'], -18000)
        clock.update(mon=11, day=3)
        self.assertIsNone(api.decode('time_settings', rows, '', 0)['offset_seconds'])
        clock.update(mon=12)
        self.assertEqual(api.decode('time_settings', rows, '', 0)['utc_offset_seconds'], -21600)
        del dst['offset']
        self.assertIsNone(api.decode('time_settings', rows, '', 0)['offset_seconds'])

    def test_resolution_options_are_paired_and_filtered(self):
        sample = row('GetEnc')
        sample['range'] = dict(Enc=dict(mainStream=dict(size=['1920*1080', 'discard', '640x360'])))
        stream = api.decode('stream_capabilities', [sample], '', 0)['profiles'][0]['mainStream']
        self.assertEqual(stream.get('resolutions'), ['1920x1080', '640x360'])

    def test_untrusted_device_fields(self):
        sample = row('GetDevInfo', DevInfo=dict(model='invalid/path', hardVer='..', firmVer=' '))
        data = api.decode('device_info', [sample], '', 0)
        for key in ('model', 'hardware_version', 'firmware'):
            self.assertIsNone(data[key])