#!/usr/bin/env python3
"""Bounded synthetic MLT responsiveness benchmark; never opens a user project."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from film.core import ROOT, Workspace, unpack


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', type=Path, default=ROOT/'reports/maintenance'/('benchmark-'+time.strftime('%Y%m%dT%H%M%S')+'-'+uuid.uuid4().hex[:6]+'.json'))
    args = parser.parse_args()
    if args.report.exists() or args.report.with_suffix('.png').exists():
        parser.error('Use a new report path to preserve previous benchmark evidence')
    report = {'evidence': 'isolated synthetic, real installed MLT/FFmpeg',
              'profile': {'width': 1280, 'height': 720, 'fps': 30, 'frames': 60},
              'limits': '2 seconds, one clip, no effects, one engine worker; not real-footage or long-film qualification',
              'times_seconds': {}}
    timing = report['times_seconds']
    with tempfile.TemporaryDirectory(prefix='filmeditor-maintenance-benchmark-') as temp:
        ws = Workspace(Path(temp)/'workspace')
        try:
            ffmpeg = ws.executable('ffmpeg')
            ffprobe = ws.executable('ffprobe')
            source = Path(temp)/'synthetic.mp4'
            t = time.perf_counter()
            subprocess.run([ffmpeg, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                            'testsrc2=size=1280x720:rate=30', '-f', 'lavfi', '-i',
                            'sine=frequency=440:sample_rate=48000', '-t', '2',
                            '-c:v', 'libx264', '-preset', 'ultrafast', '-threads', '1',
                            '-pix_fmt', 'yuv420p', '-color_primaries', 'bt709', '-color_trc', 'bt709',
                            '-colorspace', 'bt709', '-c:a', 'aac', '-movflags', '+faststart', str(source)],
                           check=True, capture_output=True, timeout=60)
            timing['fixture_generation'] = time.perf_counter()-t
            with source.open('rb') as stream:
                asset = ws.ingest(stream, source.stat().st_size, source.name, 'footage')
            t = time.perf_counter()
            unpack(ws.call('film_new_project', {'name': 'speed', 'width': 1280, 'height': 720, 'fps_num': 30, 'fps_den': 1}))
            timing['cold_engine_project_start'] = time.perf_counter()-t
            for number in range(3):
                t = time.perf_counter()
                ws.probe(asset['id'])
                timing['probe_'+str(number)] = time.perf_counter()-t
            path = str(ws.active())
            t = time.perf_counter()
            snap = unpack(ws.forward('inspect_project', {'path': path}))
            timing['inspect_project'] = time.perf_counter()-t
            track = next(track['track_id'] for track in snap['tracks'] if track['name']=='V1')
            t = time.perf_counter()
            unpack(ws.forward('edit_project', {'project_path': path, 'expected_revision': snap['revision'],
                    'operations': [{'op': 'add_clip', 'track': track, 'path': asset['path'], 'position_frame': 0,
                                    'in_frame': 0, 'out_frame': 59}]}))
            timing['one_clip_edit'] = time.perf_counter()-t
            snap = unpack(ws.forward('inspect_project', {'path': path}))
            frame = ws.root/'cache/benchmark.png'
            t = time.perf_counter()
            unpack(ws.forward('render_preview', {'project_path': path, 'output_path': str(frame), 'frame': 30}))
            timing['frame_preview'] = time.perf_counter()-t
            output = ws.root/'exports/benchmark.mp4'
            t = time.perf_counter()
            job = unpack(ws.forward('start_render', {'project_path': path, 'expected_revision': snap['revision'],
                    'output_path': str(output), 'preset': 'h264-high', 'overwrite': False,
                    'consumer_properties': {'threads': '1', 'pix_fmt': 'yuv420p', 'progressive': '1'}}))
            deadline = time.monotonic()+90
            while time.monotonic()<deadline:
                state = unpack(ws.forward('render_status', {'job_id': job['job_id']}))
                if state['status'] not in ('queued', 'running'):
                    break
                time.sleep(.1)
            else:
                raise TimeoutError('Bounded render exceeded 90 seconds')
            if state['status']!='completed':
                raise RuntimeError('Synthetic render did not complete: '+state['status'])
            timing['export_wall'] = time.perf_counter()-t
            report['engine_elapsed_seconds'] = state.get('elapsed_seconds')
            report['wall_export_fps'] = 60/timing['export_wall']
            report['wall_export_realtime_factor'] = 2/timing['export_wall']
            probe = json.loads(subprocess.check_output([ffprobe, '-v', 'error', '-count_frames', '-show_streams',
                                  '-show_format', '-of', 'json', str(output)], timeout=30))
            video = next(s for s in probe['streams'] if s['codec_type']=='video')
            assert int(video['nb_read_frames'])==60, video['nb_read_frames']
            assert abs(float(probe['format']['duration'])-2)<.1
            subprocess.run([ffmpeg, '-nostdin', '-v', 'error', '-i', str(output), '-f', 'null', '-'],
                           check=True, capture_output=True, timeout=30)
            report['verified'] = {'frames': 60, 'duration_seconds': float(probe['format']['duration']),
                                  'full_decode': True, 'output_sha256': hashlib.sha256(output.read_bytes()).hexdigest()}
            args.report.parent.mkdir(parents=True, exist_ok=True)
            picture = args.report.with_suffix('.png')
            picture.write_bytes(frame.read_bytes())
            report['preview_evidence'] = str(picture)
        finally:
            ws.close()
    report['temporary_workspace_removed'] = True
    args.report.write_text(json.dumps(report, indent=2)+'\n')
    print(json.dumps(report, indent=2))


if __name__=='__main__':
    main()
