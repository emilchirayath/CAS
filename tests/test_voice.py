import asyncio
import json
import os
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from app.main import create_app
from app.voice_access import Budget
from app.wake import WakeGate


class FakeLive:
    def __init__(self):
        self.sent = []
        self.events = asyncio.Queue()
        self.closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        self.closed = True

    async def send(self, msg):
        data = json.loads(msg)
        self.sent.append(data)
        if 'text' in data.get('realtimeInput', {}):
            await self.events.put({'serverContent': {'turnComplete':True,'modelTurn': {'parts': [
                {'inlineData': {'mimeType':'audio/pcm;rate=24000','data':'AAAAAA=='}}]}}})
        if 'audio' in data.get("realtimeInput", {}):
            await self.events.put({'serverContent':{'inputTranscription':{'text':'Hey Cassie, what happened?'}}})
            await self.events.put({'toolCall': {'functionCalls':[{'name':'read_dashboard','id':'1'}]}})
        if 'toolResponse' in data:
            await self.events.put({'serverContent': {'turnComplete':True}})

    async def recv(self):
        return '{"setupComplete":{}}'

    def __aiter__(self):
        return self

    async def __anext__(self):
        return json.dumps(await self.events.get())


class VoiceTests(unittest.TestCase):
    def setUp(self):
        self.origin = 'https://driver.example'
        self.headers = {'x-cas-driver':'one', 'x-cas-proxy':'t'*40, 'origin': self.origin}
        env = patch.dict(os.environ, CAS_PROXY_TOKEN='t'*40, CAS_PUBLIC_ORIGIN=self.origin,
                         GEMINI_API_KEY='simulated')
        env.start()
        self.addCleanup(env.stop)
        self.client = TestClient(create_app(), base_url=self.origin)
        self.addCleanup(self.client.close)

    def test_proxy_required_for_dashboard_and_voice(self):
        self.assertEqual(self.client.get('/').status_code,403)
        self.assertEqual(self.client.get('/',headers=self.headers).status_code,200)
        self.assertTrue(self.client.get('/api/assistant',headers=self.headers).json()['enabled'])
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect('wss://driver.example/ws/assistant',
                     headers={**self.headers,'origin':'https://elsewhere.example'}):
                self.fail("wrong origin")

    def test_conversation_and_warning_voice(self):
        main, notice = FakeLive(), FakeLive()
        with patch('app.assistant.connect',side_effect=[main,notice,FakeLive()]), patch('app.assistant.budget',Budget()):
            with self.client.websocket_connect('wss://driver.example/ws/assistant',headers=self.headers) as ws:
                self.assertTrue(ws.receive_json()['ready'])
                data={'alerts':[{'level':'high','side':'Right'}],'recent_events':[{'state':'detected'}]}
                ws.send_json({'kind':'snapshot','data':data})
                ws.send_json({'kind':'notice','seq':1})
                self.assertEqual(ws.receive_json(),{'notice':1,'pcm':'AAAAAA=='})
                ws.send_json({'kind':'cancel'})
                ws.send_bytes(bytes(1280))
                self.assertTrue(ws.receive_json()['awake'])
                self.assertEqual(ws.receive_bytes(),bytes(4))
                self.assertTrue(ws.receive_json()['turnEnded'])
                self.assertFalse(notice.closed)
                self.assertEqual(main.sent[-2]['toolResponse']['functionResponses'][0]['response']['result'],data)
                ws.send_json({'kind':'snapshot','data':{'alerts':[{'level':'critical'}]}})
                ws.send_json({'kind':'notice','seq':2})
                self.assertEqual(ws.receive_json(),{'notice':2,'pcm':'AAAAAA=='})
                for stream in (main,notice):
                    cfg=stream.sent[0]['setup']['generationConfig']
                    self.assertEqual(cfg['speechConfig']['voiceConfig']['prebuiltVoiceConfig']['voiceName'],'Aoede')

    def test_independent_driver_budgets(self):
        b=Budget()
        self.assertEqual(b.begin('a'),900)
        self.assertEqual(b.begin('a'),0)
        self.assertEqual(b.begin('b'),900)
        for _ in range(8):
            self.assertTrue(b.permit('a','notice',8,60))
        self.assertFalse(b.permit('a','notice',8,60))
        self.assertTrue(b.permit('b','notice',8,60))

    def test_background_renewal_leaves_remote_quota_intact(self):
        import time
        budget = Budget()
        budget.usage['local'].append((time.monotonic(), 1800))
        self.assertEqual(budget.begin('local'), 0)
        self.assertEqual(budget.begin('local', background=True), 900)
        self.assertEqual(budget.begin('local', background=True), 0)

    def test_wake_and_follow_up(self):
        now = [100.]
        gate = WakeGate(lambda: now[0])
        self.assertFalse(gate.hear('Hey Ca'))
        self.assertTrue(gate.hear('ssie, speed?'))
        gate.finish()
        now[0] += 7
        self.assertTrue(gate.hear('What about behind me?'))
        gate.finish()
        now[0] += 9
        self.assertFalse(gate.hear('What about now?', True))

    def test_names_and_unrelated_speech(self):
        for name in ('Cassie', 'cas', 'CAS!', 'Hey Cass', 'Cas sie', 'C-A-S', 'C. A. S.', 'hello cassie, speed?'):
            self.assertTrue(WakeGate().hear(name, True), name)
        for phrase in ('castle', 'a casual call', 'Cassette', 'talk about Cassie', 'cash', 'What speed?'):
            self.assertFalse(WakeGate().hear(phrase, True), phrase)

    def test_background_reply_is_suppressed(self):
        channel = FakeLive()
        for item in ({'inputTranscription':{'text':'Background conversation'}},
                     {'modelTurn':{'parts':[{'inlineData':{'mimeType':'audio/pcm','data':'AAAAAA=='}}]}},
                     {'turnComplete':True}):
            channel.events.put_nowait({'serverContent':item})
        with patch('app.assistant.connect',return_value=channel), patch('app.assistant.budget',Budget()):
            with self.client.websocket_connect('wss://driver.example/ws/assistant',headers=self.headers) as ws:
                self.assertTrue(ws.receive_json()['ready'])
                self.assertEqual(ws.receive_json(),{'turnEnded':True})


    def test_preset_ignores_legacy_voice_hold(self):
        from app.engine import V2VEngine
        engine = V2VEngine()
        engine.radio.base_packet_loss = engine.radio.max_latency_seconds = 0
        with TestClient(create_app(engine),base_url=self.origin,headers=self.headers) as client:
            with client.websocket_connect('wss://driver.example/ws',headers=self.headers) as socket:
                socket.receive_json()
                self.assertEqual(client.post('/api/scenario/intersection_cross').status_code,202)
                first = socket.receive_json()
                alert = first['alerts'][0]
                socket.send_text('voice-hold:' + alert['alert_id'])
                for _ in range(8):
                    following = socket.receive_json()
                    self.assertGreater(following['timestamp'],first['timestamp'])
                    first = following

    def test_busy_session_can_retry(self):
        b = Budget()
        b.begin('one')
        with patch('app.assistant.budget', b):
            with self.client.websocket_connect('wss://driver.example/ws/assistant', headers=self.headers) as ws:
                with self.assertRaises(WebSocketDisconnect) as closed:
                    ws.receive_json()
                self.assertEqual(closed.exception.code, 1013)
                self.assertIn('already active', closed.exception.reason)
                self.assertIn('one', b.active)

    def test_incomplete_notice_never_plays_partial_audio(self):
        from unittest.mock import AsyncMock
        from app.assistant import WarningAudio
        live = FakeLive()
        live.events.put_nowait({'serverContent': {'modelTurn': {'parts': [
            {'inlineData': {'mimeType':'audio/pcm;rate=24000','data':'AAAAAA=='}}]}}})
        live.events.put_nowait({'serverContent': {'interrupted': True}})
        ws = AsyncMock()
        with patch('app.assistant.live', return_value=live):
            asyncio.run(WarningAudio("test").deliver(ws, 12, {}))
        ws.send_json.assert_awaited_once_with({'notice':12, 'failed':True, 'limited':False})

    def test_provider_errors_do_not_echo_secrets(self):
        from app.assistant import describe
        for error, label in [('API key restricted','restriction'), ('API key quota exceeded','quota'),
                             ('API key not valid','rejected'), ('API key leaked','leaked')]:
            result = describe(RuntimeError(error + ' sensitive-example'))
            self.assertIn(label, result)
            self.assertNotIn('sensitive-example', result)

    def test_delayed_wake_transcript_releases_reply(self):
        channel = FakeLive()
        for item in ({'modelTurn':{'parts':[{'inlineData':{'mimeType':'audio/pcm','data':'AAAAAA=='}}]}},
                     {'inputTranscription':{'text':'Cassie, speed?'}}, {'turnComplete':True}):
            channel.events.put_nowait({'serverContent':item})
        with patch('app.assistant.connect',return_value=channel), patch('app.assistant.budget',Budget()):
            with self.client.websocket_connect('wss://driver.example/ws/assistant',headers=self.headers) as ws:
                self.assertTrue(ws.receive_json()['ready'])
                self.assertTrue(ws.receive_json()['awake'])
                self.assertEqual(ws.receive_bytes(),bytes(4))
                self.assertTrue(ws.receive_json()['turnEnded'])

    def test_local_voice_moves_only_on_request(self):
        b=Budget()
        url='ws://127.0.0.1:8000/ws/assistant?background=1'
        with patch.dict(os.environ, CAS_PUBLIC_ORIGIN=''), patch('app.assistant.budget',b), patch(
                'app.assistant.connect', side_effect=[FakeLive(),FakeLive()]), TestClient(
                create_app(), headers={'origin':'http://127.0.0.1:8000'}, client=('127.0.0.1',50505)) as client:
            with client.websocket_connect(url) as first:
                self.assertTrue(first.receive_json()['ready'])
                with client.websocket_connect(url) as duplicate:
                    with self.assertRaises(WebSocketDisconnect) as busy:
                        duplicate.receive_json()
                    self.assertEqual(busy.exception.code,1013)
                with client.websocket_connect(url+'&move=1') as second:
                    self.assertTrue(second.receive_json()['ready'])
                    with self.assertRaises(WebSocketDisconnect) as moved:
                        first.receive_json()
                    self.assertEqual(moved.exception.code,4001)
                    self.assertEqual(b.active,{'local'})
                    second.send_bytes(bytes(1280))
                    self.assertTrue(second.receive_json()['awake'])

    def test_plain_warnings(self):
        from app.assistant import warning_facts
        cases = [
            ('EEBL', {}, 'car ahead braking'),
            ('SHORT_HEADWAY', {'peer_braking':True}, 'car ahead braking close to you'),
            ('BLIND_SPOT_LANE_CHANGE', {'gap_m':16.85,'closing_kmh':-25}, 'car coming up fast alongside you'),
            ('HOST_WRONG_WAY', {}, 'you are driving the wrong way'),
            ('WRONG_WAY_DRIVER', {}, 'oncoming car in your lane'),
            ('COLLISION_WARNING', {'side':'Ahead','peer_kmh':0}, 'stopped car ahead'),
            ('COLLISION_WARNING', {'side':'Right','crossing':True}, 'car crossing your path'),
            ('REAR_COLLISION', {'closing_kmh':-30}, 'car approaching fast from behind'),
            ('BLIND_CURVE_WARNING', {'peer_braking':True}, 'car braking around the bend'),
        ]
        for kind, details, expected in cases:
            result = warning_facts(dict(type=kind,level='critical',reason='technical jargon', **details))
            self.assertEqual(result['situation'],expected)
            self.assertEqual(result['delivery'],'urgent and immediate')
            self.assertNotIn('technical jargon',str(result))
        self.assertNotIn('location',warning_facts(dict(type='HOST_WRONG_WAY',side='Host')))
        self.assertEqual(warning_facts(dict(type='BLIND_SPOT_LANE_CHANGE',side='Left'))['location'],'left')

    def test_preset_directions_match_right_lane(self):
        from scenarios.blind_spot_merge import blind_spot_merge
        from scenarios.do_not_pass import do_not_pass
        from scenarios.turn_across_path import turn_across_path
        from scenarios.traffic_sudden_brake import traffic_sudden_brake_traffic
        for scenario in (blind_spot_merge, do_not_pass, turn_across_path, traffic_sudden_brake_traffic):
            for t in (0, 1, 3):
                host, *others = scenario(t)
                self.assertAlmostEqual(others[-1].y - host.y, -3.6)
                if scenario != traffic_sudden_brake_traffic:
                    self.assertEqual(host.turn_signal, 'right')
        self.assertLess(turn_across_path(1)[0].yaw_rate, 0)

    def test_warning_reuse_and_direction(self):
        chat, warning = FakeLive(), FakeLive()
        with patch('app.assistant.connect',side_effect=[chat,warning]) as connect, patch('app.assistant.budget',Budget()):
            with self.client.websocket_connect('wss://driver.example/ws/assistant',headers=self.headers) as ws:
                self.assertTrue(ws.receive_json()['ready'])
                for i,side in enumerate(['Right','Right','Left']):
                    data={'mode':'demo','alerts':[{'level':'high','type':'INTERSECTION_CONFLICT','side':side}]}
                    ws.send_json({'kind':'snapshot','data':data})
                    ws.send_json({'kind':'notice','seq':i})
                    self.assertEqual(ws.receive_json(),{'notice':i,'pcm':'AAAAAA=='})
                self.assertEqual(connect.call_count,2)
                self.assertEqual(len(warning.sent),3)
                self.assertIn('left',warning.sent[-1]['realtimeInput']['text'])
