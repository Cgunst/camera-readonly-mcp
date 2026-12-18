"""Offline SOAP fixtures. No network, accounts or device identifiers."""
import secrets
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

import onvif_read as adapter


class Reads(unittest.TestCase):
    def setUp(self):
        self.user, self.password = secrets.token_hex(), secrets.token_hex()
        self.host = secrets.token_hex(4)
        http = patch('http.client.HTTPConnection')
        self.http = http.start()
        self.addCleanup(http.stop)
        self.conn = self.http.return_value
        self.response = self.conn.getresponse.return_value
        self.response.status = 200

    def read(self, tool, **responses):
        def reply(limit):
            operation = ET.fromstring(self.conn.request.call_args.args[2]).find('{*}Body')[0]
            name = operation.tag.split('}')[-1]
            payload = responses[name]
            return (f'<Envelope><Body><{name}Response xmlns="{operation.tag[1:].split("}")[0]}">'
                    f'{payload}</{name}Response></Body></Envelope>').encode()[:limit]
        self.response.read.side_effect = reply
        return adapter.read(tool, self.host, self.user, self.password)

    def test_inventory(self):
        data = self.read('list_cameras', GetDeviceInformation=(
            '<Manufacturer>Example</Manufacturer>'
            f'<SerialNumber>{self.password}</SerialNumber>'))
        self.assertEqual(data, dict(manufacturer='Example', model=None, interface='onvif'))
        self.assertEqual(self.http.call_args.args, (self.host, 80))
        method, path, body, headers = self.conn.request.call_args.args
        self.assertEqual((method, path), ('POST', '/onvif/device_service'))
        self.assertIn('PasswordDigest', body.decode())
        self.assertNotIn(self.password.encode(), body)
        self.assertIn('/GetDeviceInformation', headers['Content-Type'])
        self.conn.close.assert_called_once()

    def test_role_only_for_current_user(self):
        data = self.read('device_info', GetDeviceInformation=(
            f'<Manufacturer>{self.password}</Manufacturer>'
            f'<HardwareId>{self.user}</HardwareId>'),
            GetUsers=('<User><UserLevel>Administrator</UserLevel></User>'
                      f'<User><Username>{self.user}</Username><UserLevel>Operator</UserLevel></User>'))
        self.assertEqual(data, dict(model=None, manufacturer=None, firmware=None,
                                    hardware_version=None, uptime_seconds=None, account_role='Operator'))

    def test_denied_user_list_preserves_info(self):
        self.response.read.side_effect = None
        self.response.read.return_value = b'<Envelope><Body><GetDeviceInformationResponse></GetDeviceInformationResponse></Body></Envelope>'
        self.conn.getresponse.side_effect = [self.response, OSError(self.password)]
        data = adapter.read('device_info', self.host, self.user, self.password)
        self.assertIsNone(data['model'])
        self.assertIsNone(data['account_role'])

    def test_redirect_is_not_success(self):
        self.response.status = 302
        data = self.read('list_cameras', GetDeviceInformation='')
        self.assertEqual(data, dict(interface=None, model=None, manufacturer=None))
        self.response.read.assert_not_called()
        self.http.assert_called_once()

    def test_invalid_reply_unavailable(self):
        for raw in (b'<', b'<Envelope><Body><Fault/></Body></Envelope>', b' ' * 262145,
                    b'<!DOCTYPE Envelope><Envelope><Body><GetDeviceInformationResponse/></Body></Envelope>'):
            with self.subTest(size=len(raw)):
                self.response.read.return_value = raw
                data = adapter.read('list_cameras', self.host, self.user, self.password)
                self.assertIsNone(data['interface'])

    def test_streams(self):
        data = self.read('stream_settings', GetProfiles=(
            '<Profiles><VideoEncoderConfiguration><Encoding>H264</Encoding>'
            '<Resolution><Width>640</Width><Height>480</Height></Resolution>'
            '<RateControl><FrameRateLimit>25</FrameRateLimit><BitrateLimit>512</BitrateLimit>'
            '</RateControl><H264><GovLength>50</GovLength></H264></VideoEncoderConfiguration></Profiles>'
            '<Profiles><VideoEncoderConfiguration><Encoding>JPEG</Encoding></VideoEncoderConfiguration></Profiles>'))
        self.assertEqual(data['streams'], [
            dict(codec='H264', width=640, height=480, fps=25, bitrate_kbps=512,
                 bitrate_mode=None, keyframe_interval=50),
            dict(codec='JPEG', width=None, height=None, fps=None, bitrate_kbps=None,
                 bitrate_mode=None, keyframe_interval=None)])
        self.assertEqual(self.conn.request.call_args.args[1], '/onvif/media_service')

    def test_encoder_options(self):
        data = self.read('stream_capabilities', GetVideoEncoderConfigurationOptions=(
            '<Options><H264><ResolutionsAvailable><Width>640</Width><Height>480</Height>'
            '</ResolutionsAvailable><FrameRateRange><Min>1</Min><Max>30</Max></FrameRateRange>'
            '</H264><Extension><H264><BitrateRange><Min>64</Min><Max>2048</Max>'
            '</BitrateRange></H264></Extension></Options>'))
        self.assertEqual(data['codecs'], [dict(codec='H264', resolutions=[[640, 480]],
                         fps=[1, 30], bitrate_kbps=[64, 2048], bitrate_mode=None, keyframe_interval=None)])

    def test_clock(self):
        with patch('time.time', return_value=1):
            data = self.read('time_settings', GetSystemDateAndTime=(
                '<SystemDateAndTime><DateTimeType>NTP</DateTimeType><TimeZone><TZ>UTC</TZ></TimeZone>'
                '<UTCDateTime><Time><Hour>0</Hour><Minute>0</Minute><Second>3</Second></Time>'
                '<Date><Year>1970</Year><Month>1</Month><Day>1</Day></Date></UTCDateTime></SystemDateAndTime>'),
                GetNTP='<NTPInformation><FromDHCP>false</FromDHCP><NTPManual><DNSname>example.invalid</DNSname></NTPManual></NTPInformation>')
        self.assertEqual(data, dict(camera_utc='1970-01-01T00:00:03+00:00', offset_seconds=2,
                                    timezone='UTC', sync_mode='NTP', sync_status=None, ntp_server='example.invalid'))

    def test_ir_mode_uses_local_path_and_source(self):
        token = secrets.token_hex()
        data = self.read('day_night_state', GetVideoSources=f'<VideoSources token="{token}"/>',
                         GetImagingSettings='<ImagingSettings><IrCutFilter>AUTO</IrCutFilter></ImagingSettings>')
        self.assertEqual(data, dict(ir_cut_filter='AUTO', day_night=None, spotlight=None))
        _, path, body, _ = self.conn.request.call_args.args
        self.assertEqual(path, '/onvif/imaging_service')
        self.assertEqual(ET.fromstring(body).findtext('.//{*}VideoSourceToken'), token)

    def test_no_subscription_or_load_guess(self):
        self.assertEqual(self.read('detection_state'), dict(motion=None, ai=None))
        self.assertEqual(self.read('performance'), dict(processor_load=None, encoder_load=None))
        with self.assertRaises(ValueError):
            self.read('unknown')
        self.http.assert_not_called()

    def test_total_budget_even_if_transport_stalls(self):
        import threading
        import time
        release = threading.Event()
        started = time.monotonic()
        def stall():
            release.wait(0.4)
            return self.response

        self.conn.getresponse.side_effect = stall
        try:
            with patch.object(adapter, '_BUDGET', 0.05, create=True):
                data = self.read('device_info', GetDeviceInformation='', GetUsers='')
            self.assertLess(time.monotonic() - started, 0.3)
            self.assertIsNone(data['account_role'])
            self.http.assert_called_once()
        finally:
            release.set()

    def test_rejects_non_host_input(self):
        for suffix in (':8080', '/other', '@other', '?query', '#fragment'):
            with self.assertRaises(ValueError):
                adapter.read('list_cameras', self.host + suffix, self.user, self.password)
        self.http.assert_not_called()

    def test_posix_zone_and_missing_clock(self):
        zone = 'STD6DST,M3.2.0,M11.1.0'
        data = self.read('time_settings', GetSystemDateAndTime=(
            f'<SystemDateAndTime><TimeZone><TZ>{zone}</TZ></TimeZone></SystemDateAndTime>'), GetNTP='')
        self.assertEqual(data['timezone'], zone)
        self.assertIsNone(data['offset_seconds'])