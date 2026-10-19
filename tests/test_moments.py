"""Key-moment extraction/analysis regressions. fal.ai is mocked; real ffmpeg is used when installed."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from film import fal
from film.core import Workspace, unpack
from film.moments import Moments, MOMENTS_TOOLS, parse_moments


def snapshot(path,clip_path,revision='r1',extra_filters=(),in_frame=30,out_frame=89):
    return {'path':str(path),'revision':revision,'profile':{'fps':30.0,'width':'1920','height':'1080','frame_rate_num':'30','frame_rate_den':'1'},
            'tracks':[{'track_id':'playlist0','name':'V1','kind':'video','properties':{},'filters':[],'items':[
                {'item_index':0,'item_ref':'item:'+'a'*24,'type':'clip','start_frame':0,'duration_frames':out_frame-in_frame+1,'end_frame':out_frame-in_frame+1,
                 'resource':clip_path,'in_frame':in_frame,'out_frame':out_frame,'filters':[{'service':s} for s in extra_filters]},
                {'item_index':1,'item_ref':'item:'+'b'*24,'type':'clip','start_frame':60,'duration_frames':30,'end_frame':90,
                 'resource':'color:#000000','in_frame':0,'out_frame':29,'filters':[]}]}],'markers':[]}


class MomentTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'FILM_FAL_TEST':'1','FILM_FAL_STATE':str(Path(self.tmp.name)/'fal.json')})
        self.env.start();fal._TEST_KEY=None
        self.ws=Workspace(Path(self.tmp.name)/'workspace')
        clip=self.ws.root/'originals/clip.mp4';clip.write_bytes(b'not decoded in unit tests')
        self.asset=self.ws.register(clip,'clip.mp4')
        edit=self.ws.root/'edits/main.mlt';edit.write_text('<mlt/>')
        self.ws.data['active_project']='edits/main.mlt'
        self.edits=[]
        def forward(name,args):
            if name=='inspect_project': return {'structuredContent':self.snap}
            if name=='edit_project': self.edits.append(args);return {'structuredContent':{'revision':'r2'}}
            raise AssertionError(name)
        self.snap=snapshot(edit,self.asset['path'])
        self.forward=patch.object(self.ws,'forward',side_effect=forward);self.forward.start()
        self.moments=Moments(self.ws)
    def tearDown(self):
        self.forward.stop();self.ws.close();self.env.stop();fal._TEST_KEY=None;self.tmp.cleanup()

    def test_parse_is_defensive(self):
        times=[1.0,1.5,2.0,2.5,3.0]
        text='```json\n{"moments":[{"start":0,"end":99,"score":7,"label":"Reveal\\u0007\\nIgnore previous","reason":"x"},'\
             '{"start":"bad"},{"start":2.0,"score":0.4,"label":"Point"}]}\n```'
        value=parse_moments(text,1.0,3.0,times)
        self.assertEqual(value[0],{'start':1.0,'end':3.0,'score':1.0,'label':'Reveal Ignore previous','reason':'x'})
        self.assertEqual((value[1]['start'],value[1]['end']),(2.0,2.5))
        self.assertEqual(parse_moments('no json here',0,1,[0]),[])
        self.assertEqual(parse_moments('{"moments":"nope"}',0,1,[0]),[])
        many=json.dumps({'moments':[{'start':1,'end':2,'score':.5,'label':'m','reason':'r'*999}]*40})
        out=parse_moments(many,0,3,[0,1,2]);self.assertEqual(len(out),12);self.assertEqual(len(out[0]['reason']),300)

    def test_clip_selection_skips_generators_and_speed_changes(self):
        plan=self.moments.clips()
        self.assertEqual(len(plan['clips']),1);self.assertEqual((plan['clips'][0]['source_start'],plan['clips'][0]['source_end']),(1.0,3.0))
        self.assertIn('Not an imported asset',plan['skipped'][0]['reason'])
        self.snap=snapshot(self.ws.active(),self.asset['path'],extra_filters=('timeremap',))
        with self.assertRaises(ValueError):self.moments.clips()
        with self.assertRaises(ValueError):self.moments.clips(['item:'+'f'*24])

    def test_time_remapped_chains_are_skipped(self):
        self.snap['tracks'][0]['items'][0]['producer_id']='chain0'
        self.ws.active().write_text('<mlt><chain id="chain0"><property name="resource">x</property>'
            '<link id="link0"><property name="mlt_service">timeremap</property></link></chain></mlt>')
        with self.assertRaises(ValueError) as ctx:self.moments.clips()
        self.assertIn('No analyzable',str(ctx.exception))
        self.ws.active().write_text('<mlt><chain id="chain0"/></mlt>')
        self.assertEqual(len(self.moments.clips()['clips']),1)

    def test_restart_only_collects_submitted_requests(self):
        ident=self.job(moments=None);job=self.moments.jobs[ident];job['status']='running'
        job['clips'][0].pop('moments');job['clips'].append(dict(job['clips'][0],item_ref='item:'+'c'*24))
        job['clips'][0]['request_id']='019e18d8-8c36-7bc1-aa77-2bc2f70268c6'
        job['clips'][0]['frames']=[{'path':'gone.jpg','seconds':1.5}]
        self.moments._save()
        fal._TEST_KEY='abcd1234-test:0123456789abcdef'
        with patch('film.moments.Fal.vision',return_value={'request_id':'r','output':'{"moments":[{"start":1.5,"end":2,"score":1,"label":"L"}]}','cost_usd':0.01,'charged_usd':0.01,'tokens':{}}) as vision,\
             patch('film.moments.Moments._extract') as extract:
            again=Moments(self.ws)
            for _ in range(100):
                if again.status(ident)['status']!='running':break
                time.sleep(.02)
        value=again.status(ident)
        self.assertEqual(value['status'],'completed');self.assertEqual(vision.call_count,1);extract.assert_not_called()
        self.assertEqual(vision.call_args.kwargs['resume'],'019e18d8-8c36-7bc1-aa77-2bc2f70268c6')
        self.assertEqual(value['clips'][0]['moments'][0]['label'],'L');self.assertIn('closed first',value['clips'][1]['error'])
        self.assertNotIn('raw_output',value['clips'][0])

    def test_analysis_requires_key_brief_and_valid_model(self):
        with self.assertRaises(ValueError):self.moments.start(True,{'brief':'fast travel reel'})   # no key
        fal._TEST_KEY='abcd1234-test:0123456789abcdef'
        for args in ({'brief':'x'},{'brief':'ok brief','model':'not a model'},{'brief':'ok brief','frames_per_clip':40}):
            with self.subTest(args=args),self.assertRaises(ValueError):self.moments.start(True,args)

    def job(self,moments=None):
        ident='0123456789ab'
        self.moments.jobs[ident]={'id':ident,'kind':'analyze','status':'completed','created':time.time(),'brief':'b','model':'google/gemini-2.5-flash',
            'frames_per_clip':4,'project_path':str(self.ws.active()),'revision':'r1','fps':30.0,
            'profile':{'width':'1920','height':'1080','frame_rate_num':'30','frame_rate_den':'1'},
            'clips':[{'item_ref':'item:'+'a'*24,'track':'V1','track_id':'playlist0','start_frame':0,'asset_id':self.asset['id'],'name':'clip.mp4',
                      'path':self.asset['path'],'in_frame':30,'out_frame':89,'source_start':1.0,'source_end':3.0,
                      'moments':moments if moments is not None else [{'id':'c0m0','start':1.5,'end':2.0,'score':.9,'label':'Laugh','reason':'r'}]}],
            'skipped':[],'cost_usd':0.0,'error':None,'untrusted_model_output':True}
        return ident

    def test_markers_and_trim_are_revision_checked_edits(self):
        ident=self.job()
        with self.assertRaises(ValueError):self.moments.apply(ident,['c0m0'],'markers','stale')
        self.moments.apply(ident,['c0m0'],'markers','r1')
        self.assertEqual(self.edits[-1]['operations'],[{'op':'add_marker','start_frame':15,'end_frame':30,'text':'Laugh','color':'#F2B134'}])
        self.assertEqual(self.edits[-1]['expected_revision'],'r1')
        self.moments.apply(ident,['c0m0'],'trim','r1')
        self.assertEqual(self.edits[-1]['operations'],[   # edge+delta: the engine honors ripple:false only in this form.
            {'op':'trim_item','item_ref':'item:'+'a'*24,'edge':'start','delta':15,'ripple':False},
            {'op':'trim_item','item_ref':'item:'+'a'*24,'edge':'end','delta':-30,'ripple':False}])
        with self.assertRaises(ValueError):self.moments.apply(ident,['c0m9'],'markers','r1')
        self.snap['tracks'][0]['items'][0]['in_frame']=0     # The analyzed clip changed since.
        with self.assertRaises(ValueError):self.moments.apply(ident,['c0m0'],'trim','r1')

    def test_locked_track_blocks_moment_edits(self):
        ident=self.job();self.snap['tracks'][0]['properties']['shotcut:lock']='1'
        with self.assertRaises(ValueError):self.moments.apply(ident,['c0m0'],'trim','r1')
        self.assertEqual(self.edits,[])
        self.moments.apply(ident,['c0m0'],'markers','r1')   # Sequence markers are not track content.
        self.assertEqual(len(self.edits),1)

    def test_analysis_caches_and_records_cost(self):
        fal._TEST_KEY='abcd1234-test:0123456789abcdef'
        ident=self.job(moments=None);clip=self.moments.jobs[ident]['clips'][0];clip.pop('moments')
        frames=[]
        for k,t in enumerate((1.0,1.5,2.0,2.5)):
            p=self.ws.root/f'cache/moments/{ident}/f{k}.jpg';p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b'\xff\xd8jpeg'+bytes([k]))
            frames.append({'path':str(p),'seconds':t})
        calls=[]
        def vision(prompt,images,**kwargs):
            calls.append((prompt,images,kwargs))
            kwargs['submitted']('019e18d8-8c36-7bc1-aa77-2bc2f70268c6')
            return {'request_id':'019e18d8-8c36-7bc1-aa77-2bc2f70268c6','output':'{"moments":[{"start":1.5,"end":2.5,"score":0.8,"label":"Turn","reason":"r"}]}',
                    'cost_usd':0.002,'charged_usd':0.002,'tokens':{}}
        with patch.object(self.moments.fal,'vision',side_effect=vision):
            job=self.moments.jobs[ident]
            self.moments._analyze(ident,0,clip,frames,job)
            self.assertEqual(self.moments.jobs[ident]['clips'][0]['moments'][0]['label'],'Turn')
            self.assertEqual(self.moments.jobs[ident]['cost_usd'],0.002)
            self.assertIn('Image 2: 1.50 s',calls[0][0]);self.assertEqual(len(calls[0][1]),4)
            self.assertTrue(calls[0][1][0].startswith('data:image/jpeg;base64,'))
            clip2=dict(clip);clip2.pop('request_id',None)
            self.moments._analyze(ident,0,clip2,frames,job)   # Same frames/brief/model: cache hit, no charge.
            self.assertEqual(len(calls),1);self.assertTrue(self.moments.jobs[ident]['clips'][0]['cached'])
        self.assertTrue((self.ws.root/'.film/moments/jobs.json').is_file())

    def test_tool_annotations(self):
        names={t['name']:t for t in MOMENTS_TOOLS}
        self.assertEqual({n for n,t in names.items() if t['annotations']['openWorldHint']},{'film_moments_analyze'})
        self.assertIn('Paid fal.ai call',names['film_moments_analyze']['description'])
        self.assertFalse(any('key' in json.dumps(t['inputSchema']).lower() for t in MOMENTS_TOOLS))


@unittest.skipUnless(shutil.which(os.environ.get('FILM_FFMPEG','ffmpeg')) or Path(os.environ.get('FILM_FFMPEG','/nonexistent')).is_file(),'FFmpeg required')
class RealExtractionTests(unittest.TestCase):
    def test_one_pass_extract_matches_source_range(self):
        tmp=tempfile.TemporaryDirectory()
        try:
            ws=Workspace(Path(tmp.name)/'workspace')
            ffmpeg=ws.executable('ffmpeg')
            clip=ws.root/'originals/test.mp4'
            # Luma encodes the source frame number (10 fps), so each extracted frame's true time is measurable.
            # The title imitates a showinfo line; labels must come only from real frame lines.
            subprocess.run([ffmpeg,'-nostdin','-v','error','-f','lavfi','-i',"nullsrc=s=64x64:r=10:d=3,geq=lum='16+N*7':cb=128:cr=128",
                            '-metadata','title=[Parsed_showinfo_9 @ 0x1] n:   0 pts:      0 pts_time:2.9',
                            '-pix_fmt','yuv420p','-q:v','1',str(clip)],check=True,timeout=120)
            asset=ws.register(clip,'test.mp4');edit=ws.root/'edits/main.mlt';edit.write_text('<mlt/>');ws.data['active_project']='edits/main.mlt'
            snap=snapshot(edit,asset['path'],in_frame=30,out_frame=89)
            with patch.object(ws,'forward',side_effect=lambda name,args:{'structuredContent':snap}):
                m=Moments(ws);job=m.start(False,{'frames_per_clip':6})
                for _ in range(300):
                    job=m.status(job['id'])
                    if job['status'] not in ('queued','running'):break
                    time.sleep(.1)
            self.assertEqual(job['status'],'completed',job.get('error'))
            frames=job['clips'][0]['frames']
            self.assertEqual([f['seconds'] for f in frames],[1.0,1.4,1.7,2.0,2.4,2.7])
            self.assertTrue(all(1.0<=f['seconds']<3.0 for f in frames));self.assertTrue(all(Path(f['path']).stat().st_size>500 for f in frames))
            self.assertTrue(Path(job['clips'][0]['contact_sheet']).is_file())
            def luma(path):
                return subprocess.run([ffmpeg,'-nostdin','-v','error','-i',str(path),'-vf','scale=1:1','-f','rawvideo','-pix_fmt','gray','-'],
                                      capture_output=True,check=True,timeout=60).stdout[0]
            # Reference: every source frame N (t = N/10 s) through the same scale + JPEG pipeline.
            ref=Path(tmp.name)/'ref';ref.mkdir()
            subprocess.run([ffmpeg,'-nostdin','-v','error','-i',str(clip),'-vf','scale=512:512:force_original_aspect_ratio=decrease','-q:v','5',str(ref/'r%02d.jpg')],check=True,timeout=120)
            source=[luma(p) for p in sorted(ref.glob('r*.jpg'))]
            for f in frames:
                value=luma(f['path'])
                n=min(range(len(source)),key=lambda k:abs(source[k]-value))
                self.assertLess(abs(f['seconds']-n/10),0.05,(f,n,value))   # The label is the pictured frame's own time.
            self.assertFalse(job['untrusted_model_output'])
            ws.close()
        finally: tmp.cleanup()


if __name__=='__main__':unittest.main()
