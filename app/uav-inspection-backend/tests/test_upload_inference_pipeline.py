"""Exercise actual video decoding and OpenCV DNN, without production assets or Torch.

The 777-byte ONNX fixture computes an input-dependent score for one fixed box.
It tests data flow, never business-model accuracy. Run this suite separately so
UAV_DATA_DIR is established before application modules are imported.
"""
import base64
import hashlib
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'requires ffmpeg/ffprobe')
class UploadInferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.env = patch.dict(os.environ, {'UAV_DATA_DIR': cls.tmp.name, 'UAV_WALL_ADMINS': 'admin'})
        cls.env.start()
        from fastapi.testclient import TestClient
        from heatmapapp.main import app
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.client.post('/api/v1/auth/login', json={'username': 'admin', 'password': 'admin123'})
        path = Path(cls.tmp.name) / 'sample.avi'
        writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'MJPG'), 12, (96, 64))
        assert writer.isOpened()
        for _ in range(12):
            writer.write(np.full((64, 96, 3), 100, np.uint8))
        writer.release()
        cls.movie = path.read_bytes()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        cls.env.stop()
        cls.tmp.cleanup()

    def data(self, response):
        self.assertEqual(response.status_code, 200, response.text[:500])
        return response.json().get('data', response.json())

    def test_actual_onnx_upload_preview_and_background_analysis(self):
        api = '/api/v1/wall/workflow'
        model = base64.b64decode((Path(__file__).parent / 'fixtures/preview_detector.onnx.b64').read_text())
        version = self.data(self.client.post(api + '/models', files={'file': ('pipeline-fixture.onnx', model)}))['id']
        check = self.data(self.client.post('/api/v1/assets/check/wall'))
        self.assertTrue(check['model_ready'], check)
        upload = self.data(self.client.post(api + '/uploads', json={
            'name': 'sample.avi', 'size': len(self.movie), 'fingerprint': hashlib.sha256(self.movie).hexdigest(),
            'task_name': 'DNN pipeline fixture', 'building': 'test', 'facade': 'test',
        }))
        self.data(self.client.put(api + '/uploads/' + upload['id'] + '/parts/0', files={'file': ('part', self.movie)}))
        task = self.data(self.client.post(api + '/uploads/' + upload['id'] + '/complete'))['id']
        url = api + '/tasks/' + task
        for color, expected in [(0, 0), (255, 1)]:
            _, jpeg = cv2.imencode('.jpg', np.full((64, 96, 3), color, np.uint8))
            result = self.data(self.client.post(url + '/detect', json={
                'model': version, 'sensitivity': .05, 'image': base64.b64encode(jpeg).decode(),
            }))
            self.assertEqual(len(result['boxes']), expected)
            self.assertEqual(len(result['detections']), expected)
            for box, detection in zip(result['boxes'], result['detections']):
                self.assertEqual(detection['bbox'], box)
                self.assertEqual(detection['name'], 'TileSpalling')
                self.assertEqual(detection['label'], '面砖脱落')
                self.assertIn('cn', detection)
                self.assertIsInstance(detection['conf'], float)
            self.assertEqual((result['width'], result['height']), (96, 64))
        self.data(self.client.post(url + '/runs', json={'model': version, 'sensitivity': .75, 'mode': 'all'}))
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            result = self.data(self.client.get(url))
            if result['runs'][0]['state'] not in {'queued', 'running'}:
                break
            time.sleep(.05)
        self.assertEqual(result['runs'][0]['state'], 'completed', result['runs'])
        self.assertEqual(result['runs'][0]['frame_count'], 12)
        self.assertEqual(result['counts']['pending'], 1)

    def test_roof_detection_persists_evidence_and_review(self):
        api = '/api/v1/roof'
        model = base64.b64decode((Path(__file__).parent / 'fixtures/preview_detector.onnx.b64').read_text())
        # Append the standard ONNX ModelProto metadata entry to the real test network.
        label = '屋面裂缝'
        names = repr({0: label}).encode()
        metadata = b'\x0a\x05names\x12' + bytes([len(names)]) + names
        model += b'\x72' + bytes([len(metadata)]) + metadata
        srt = b'1\n00:00:00,000 --> 00:00:01,000\n[latitude: 24.83] [longitude: 102.84] [rel_alt: 32]\n'
        path = Path(self.tmp.name) / 'roof-samples.avi'
        writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'MJPG'), 12, (96, 64))
        self.assertTrue(writer.isOpened())
        for color in (100, 100, 0):
            for _ in range(12):
                writer.write(np.full((64, 96, 3), color, np.uint8))
        writer.release()
        upload = self.data(self.client.post(api + '/tasks/upload', data={'task_name': 'Roof fixture'},
            files={'video': ('fixture.avi', path.read_bytes()), 'srt': ('flight.SRT', srt)}))
        url = api + '/tasks/' + upload['task_id']
        task = self.data(self.client.get(url))
        self.assertEqual(self.client.get(task['srt_url']).content, srt)
        categories = self.data(self.client.get('/api/v1/assets/categories'))
        category = next(item for item in categories if item['key'] == 'roof-model')
        self.assertEqual(Path(category['target']), Path('uav-inspection-backend/roofapp'))
        asset_url = '/api/v1/assets/upload'
        self.assertEqual(self.client.post(asset_url, data={'category': 'roof-model', 'subdir': 'wrong'},
                                        files={'files': ('fixture.onnx', model)}).status_code, 422)
        self.data(self.client.post(asset_url, data={'category': 'roof-model'},
                                   files={'files': ('fixture.ONNX', model)}))
        self.assertEqual(self.data(self.client.get(api + '/model'))['name'], 'roof-best.onnx')
        with patch('assetsapp.api.CHUNK_SIZE', 300):
            init = self.data(self.client.post(asset_url + '/init', data={
                'category': 'roof-model', 'filename': 'custom.onnx', 'size': len(model), 'overwrite': True,
            }))
        for index, part in enumerate(range(0, len(model), init['chunkSize'])):
            self.data(self.client.post(asset_url + '/chunk',
                data={'upload_id': init['uploadId'], 'index': index},
                files={'file': ('part', model[part:part + init['chunkSize']])}))
        self.data(self.client.post(asset_url + '/complete', data={'upload_id': init['uploadId']}))
        self.assertEqual(self.client.post(asset_url, data={'category': 'roof-model', 'overwrite': True},
                                        files={'files': ('wrong.onnx', b'invalid')}).status_code, 422)
        _, image = cv2.imencode('.jpg', np.full((64, 96, 3), 100, np.uint8))
        preview = self.data(self.client.post(api + '/detect-frame', data={'confidence': .93},
                            files={'image': ('frame.jpg', image.tobytes(), 'image/jpeg')}))
        self.assertEqual([item['class_name'] for item in preview['boxes']], [label])
        self.assertEqual(self.data(self.client.get(url + '/defects'))['defects'], [])
        self.assertTrue(self.data(self.client.post('/api/v1/assets/check/roof'))['model_ready'])
        result = self.client.post(url + '/analysis', json={'confidence': .93})
        self.assertEqual(result.status_code, 202, result.text)
        self.assertEqual(self.data(self.client.get(url))['status'], 'completed')
        results = self.data(self.client.get(url + '/defects'))
        self.assertEqual(len(results['defects']), 1)
        item = results['defects'][0]
        self.assertEqual(item['class_name'], label)
        box = {key: item[key] for key in ('bbox', 'class_name', 'confidence')}
        self.assertEqual(results['playback'], {'sample_interval_ms': 1000, 'frames': [
            {'video_time_ms': 0, 'boxes': [box]},
            {'video_time_ms': 1000, 'boxes': [box]},
            {'video_time_ms': 2000, 'boxes': []},
        ]})
        self.assertEqual(item['review_status'], 'pending')
        self.assertEqual(self.client.get(item['screenshot_path']).status_code, 200)
        self.data(self.client.put(url + '/defects/' + item['id'] + '/review', json={'review_status': 'confirmed'}))
        result = self.client.post(url + '/analysis', json={'confidence': .93})
        self.assertEqual(result.status_code, 202, result.text)
        reviewed = self.data(self.client.get(url + '/defects'))['defects']
        self.assertEqual([(row['id'], row['review_status']) for row in reviewed], [(item['id'], 'confirmed')])

    def test_roof_onnx_two_classes_in_both_output_layouts(self):
        from roofapp import runtime
        source = Path(self.tmp.name) / 'two-classes.onnx'
        names = repr({0: '屋面裂缝', 1: '排水口堵塞'}).encode()
        metadata = b'\x0a\x05names\x12' + bytes([len(names)]) + names
        source.write_bytes(b'\x72' + bytes([len(metadata)]) + metadata)
        rows = np.array([[320, 320, 150, 100, .91, .01], [320, 320, 150, 100, .02, .89]], np.float32)
        for output in (rows.T[None, ...], rows[None, ...]):
            with patch.object(cv2.dnn, 'readNetFromONNX') as load_net:
                load_net.return_value.forward.return_value = output
                result = runtime.load_onnx(source)(np.zeros((640, 640, 3), np.uint8), .30)
            self.assertEqual([name for name, _, _ in result], ['屋面裂缝', '排水口堵塞'])

    def test_task_uploads_convert_video_and_reject_broken_files(self):
        for module in ('power', 'telecom', 'rose'):
            with self.subTest(module=module):
                files = {'video': ('sample.avi', self.movie)}
                if module != 'power':
                    files['srt'] = ('flight.srt', b'1\n00:00:00,000 --> 00:00:01,000\nfixture\n')
                result = self.data(self.client.post(f'/api/v1/{module}/tasks/upload',
                    data={'task_id': 'converted-fixture', 'task_name': 'fixture'}, files=files))
                url = result.get('url') or result.get('video_url') or result['video_path']
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                path = Path(self.tmp.name) / f'{module}-download.mp4'
                path.write_bytes(response.content)
                capture = cv2.VideoCapture(str(path))
                try:
                    self.assertTrue(capture.read()[0])
                    self.assertEqual(int(capture.get(cv2.CAP_PROP_FRAME_COUNT)), 12)
                finally:
                    capture.release()
        broken = self.client.post('/api/v1/power/tasks/upload', files={'video': ('broken.mp4', b'not-video')})
        self.assertEqual(broken.status_code, 422)

    def test_video_only_tasks_remain_visible_without_subtitles(self):
        for module in ('telecom', 'rose'):
            result = self.data(self.client.post(f'/api/v1/{module}/tasks/upload',
                data={'task_id': 'without-subtitles'}, files={'video': ('sample.avi', self.movie)}))
            self.assertEqual(result.get('srt_url', result.get('srt_path')), '')
            endpoint = '/api/v1/telecom/tasks' if module == 'telecom' else '/api/v1/rose/tasks/list'
            listed = self.data(self.client.get(endpoint))['tasks']
            self.assertTrue(any(item['task_id'] == result['task_id'] and not item['srt_name'] for item in listed))

    def test_material_center_small_and_chunked_video_uploads_are_playable(self):
        from assetsapp import api
        result = self.data(self.client.post('/api/v1/assets/upload', data={'category': 'power-media'},
            files={'files': ('center-small.avi', self.movie)}))
        self.assertEqual(result['saved'][0]['name'], 'center-small.avi')
        with patch.object(api, 'CHUNK_SIZE', 8192):
            upload = self.data(self.client.post('/api/v1/assets/upload/init', data={
                'category': 'power-media', 'filename': 'center-chunked.avi', 'size': len(self.movie),
            }))
            for index, start in enumerate(range(0, len(self.movie), 8192)):
                self.data(self.client.post('/api/v1/assets/upload/chunk', data={
                    'upload_id': upload['uploadId'], 'index': index,
                }, files={'file': ('part', self.movie[start:start + 8192])}))
            self.data(self.client.post('/api/v1/assets/upload/complete', data={'upload_id': upload['uploadId']}))
        videos = self.data(self.client.get('/api/v1/power/videos'))['videos']
        for name in ['center-small.mp4', 'center-chunked.mp4']:
            video = next(item for item in videos if item['name'] == name)
            response = self.client.get(video['url'])
            self.assertEqual(response.status_code, 200)
            path = Path(self.tmp.name) / ('download-' + name)
            path.write_bytes(response.content)
            capture = cv2.VideoCapture(str(path))
            try:
                self.assertTrue(capture.read()[0])
            finally:
                capture.release()


class ZModelReplacementTests(unittest.TestCase):
    def test_replacement_reloads_and_does_not_fall_back_to_old_model_on_error(self):
        from powerapp import detector
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'weights.pt'
            path.write_bytes(b'first')
            with patch.object(detector, 'MODEL_PATH', path), patch.object(detector, 'load_yolo_model') as load:
                instance = detector.PowerDetector()
                instance.model = None
                instance.load_model()
                instance.load_model()
                self.assertEqual(load.call_count, 1)
                fresh = path.with_suffix('.tmp')
                fresh.write_bytes(b'second')
                fresh.replace(path)
                instance.load_model()
                self.assertEqual(load.call_count, 2)
                path.unlink()
                from optional_inference import InferenceUnavailableError
                load.side_effect = InferenceUnavailableError('missing')
                with self.assertRaises(InferenceUnavailableError):
                    instance.load_model()
                self.assertIsNone(instance.model)

    def test_class_order_is_resolved_by_name_and_incompatible_weights_fail(self):
        from optional_inference import class_mapping
        from types import SimpleNamespace
        self.assertEqual(class_mapping(SimpleNamespace(names={0: 'Antenna', 1: 'Station'}),
                                       {3: 'Station', 4: 'Antenna'}, {3: '基站', 4: '天线'}), {0: 4, 1: 3})
        with self.assertRaisesRegex(ValueError, '类别'):
            class_mapping(SimpleNamespace(names={0: 'person'}), {3: 'Station'}, {3: '基站'})


if __name__ == '__main__':
    unittest.main()
