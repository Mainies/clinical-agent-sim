import io
import json
import unittest
from clinical_sim.speech import transcribe, SpeechError, MAX_AUDIO_BYTES

class Provider:
    def __init__(self,result): self.result=result;self.request=None
    def open(self,request,timeout): self.request=request;return io.BytesIO(json.dumps(self.result).encode())

class SpeechTests(unittest.TestCase):
    def test_audio_only_multipart_and_transcript(self):
        p=Provider({'text':'  What is recorded?  '})
        self.assertEqual(transcribe(b'synthetic-audio','audio/webm;codecs=opus','synthetic-key',p),'What is recorded?')
        self.assertEqual(p.request.full_url,'https://api.openai.com/v1/audio/transcriptions')
        self.assertIn(b'filename="question.webm"',p.request.data)
        self.assertIn(b'gpt-4o-mini-transcribe',p.request.data)
        self.assertNotIn(b'patient',p.request.data)
        self.assertNotIn(b'synthetic-key',p.request.data)
    def test_invalid_input_does_not_call_provider(self):
        for audio,mime,key in [(b'', 'audio/webm','key'),(b'a','text/plain','key'),(b'a','audio/webm',''),(b'a'*(MAX_AUDIO_BYTES+1),'audio/webm','key')]:
            p=Provider({'text':'unused'})
            with self.assertRaises(ValueError):transcribe(audio,mime,key,p)
            self.assertIsNone(p.request)
    def test_empty_or_oversized_transcript_is_not_a_question(self):
        for text in ['',None,'x'*4001]:
            with self.assertRaises(SpeechError):transcribe(b'a','audio/mp4','key',Provider({'text':text}))

class SpeechHttpTests(unittest.TestCase):
    def test_endpoint_is_separate_protected_and_does_not_start_agent(self):
        import urllib.request,urllib.error
        from unittest.mock import patch
        from test_ehr_http import Fixture
        f=Fixture()
        try:
            f.workspace.configure('synthetic-key')
            def post(headers,body=b'synthetic-audio'):
                req=urllib.request.Request(f.url+'/api/speech/transcribe',data=body,headers=headers,method='POST')
                try:r=urllib.request.urlopen(req)
                except urllib.error.HTTPError as e:r=e
                with r:return r.status,json.load(r)
            with patch('clinical_sim.app.transcribe',return_value='A synthetic question') as mock:
                status,_=post({'Content-Type':'audio/webm'})
                self.assertEqual(status,403);mock.assert_not_called()
                headers={'Content-Type':'audio/webm','X-Clinical-Workspace':'1'}
                status,body=post(headers);self.assertEqual(status,200);self.assertEqual(body['text'],'A synthetic question')
                from clinical_sim.agent import ModelConfig
                f.workspace.config = ModelConfig(base_url='http://127.0.0.1:8014/v1', api_key='local-only')
                status,_=post(headers)
                self.assertEqual(status,400)
                self.assertEqual(mock.call_count,1)
                self.assertFalse(f.workspace.runs)
                self.assertEqual(mock.call_args.args,(b'synthetic-audio','audio/webm','synthetic-key'))
                status,_=post({**headers,'Origin':'https://outside.example'})
                self.assertEqual(status,403)
        finally:f.close()
