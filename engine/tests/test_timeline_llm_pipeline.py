import json
import os
import sys

import cv2
import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from plugins.core_sources import MovieInput
from plugins.df_nodes import DfExportNode, DfGroupByNode
from plugins.input_text_file import TextFileInputNode, parse_timed_subtitles
from plugins.llm_inference import LLMInferenceNode
from plugins.output_text_export import TextExportNode


def _make_video(path: str, n_frames: int = 4, fps: float = 10.0):
    fourcc = cv2.VideoWriter_fourcc(*'mp4v')
    writer = cv2.VideoWriter(path, fourcc, fps, (32, 32))
    assert writer.isOpened(), 'Could not open VideoWriter for synthetic test video'
    for i in range(n_frames):
        frame = np.full((32, 32, 3), i * 40, dtype=np.uint8)
        writer.write(frame)
    writer.release()


def test_movie_input_outputs_fps_time_and_ended(tmp_path):
    vid = str(tmp_path / 'clip.mp4')
    _make_video(vid, n_frames=3, fps=10.0)

    node = MovieInput()
    params = {'path': vid, 'playing': True, 'loop': False, 'start_frame': 0, 'end_frame': 0, 'scrub_index': 0}

    seen_times = []
    ended_seen = False
    for _ in range(6):
        out = node.process({}, params)
        assert 'fps' in out and out['fps'] == pytest.approx(10.0, abs=0.5)
        assert 'time_s' in out
        seen_times.append(out['time_s'])
        if out.get('ended'):
            ended_seen = True
            assert out['_command']['params']['playing'] is False
            break

    assert ended_seen is True
    assert seen_times[0] == pytest.approx(0.0, abs=1e-4)
    assert seen_times[-1] > 0.0

    # Scrubbing back clears ended
    out_scrub = node.process({}, {**params, 'playing': False, 'scrub_index': 0})
    assert out_scrub['ended'] is False
    assert out_scrub['time_s'] == pytest.approx(0.0, abs=1e-4)


def test_parse_srt_and_sync_with_time_s(tmp_path):
    srt_path = tmp_path / 'sample.srt'
    srt_path.write_text(
        "1\n00:00:01,000 --> 00:00:02,500\n<i>Je pense</i> que c'est vrai.\n\n"
        "2\n00:00:04,000 --> 00:00:06,000\nAttendez,\nje m'en souviens.\n",
        encoding='utf-8',
    )

    segs = parse_timed_subtitles(srt_path.read_text(encoding='utf-8'))
    assert len(segs) == 2
    assert segs[0]['text'] == "Je pense que c'est vrai."
    assert segs[1]['start_s'] == 4.0 and segs[1]['end_s'] == 6.0

    node = TextFileInputNode()
    params = {'path': str(srt_path), 'encoding': 0, 'time_offset': 0.0, 'strip_html': True, 'reload': 0}

    out_gap = node.process({'time_s': 0.5}, params)
    assert out_gap['is_active'] is False
    assert out_gap['segment_id'] == -1
    assert out_gap['active_text'] == ''
    assert len(out_gap['table']) == 2

    out_seg1 = node.process({'time_s': 1.5}, params)
    assert out_seg1['is_active'] is True
    assert out_seg1['segment_id'] == 1
    assert out_seg1['active_text'] == "Je pense que c'est vrai."

    out_seg2 = node.process({'time_s': 5.0}, params)
    assert out_seg2['is_active'] is True
    assert out_seg2['segment_id'] == 2
    assert out_seg2['active_text'] == "Attendez, je m'en souviens."


def test_parse_vtt_and_plain_txt(tmp_path):
    vtt_path = tmp_path / 'sample.vtt'
    vtt_path.write_text(
        "WEBVTT\n\n00:01.500 --> 00:03.000 align:start\nBonjour\n",
        encoding='utf-8',
    )
    node = TextFileInputNode()
    out = node.process({'time_s': 2.0}, {'path': str(vtt_path)})
    assert out['is_active'] is True
    assert out['active_text'] == 'Bonjour'

    txt_path = tmp_path / 'notes.txt'
    txt_path.write_text("ligne 1\nligne 2\n", encoding='utf-8')
    out_txt = node.process({}, {'path': str(txt_path)})
    assert out_txt['full_text'] == "ligne 1\nligne 2\n"
    assert out_txt['active_text'] == "ligne 1\nligne 2\n"
    assert list(out_txt['table'].columns) == ['line_num', 'text']


def test_df_groupby_categorical_aggs():
    df = pd.DataFrame({
        'segment_id': [1, 1, 1, 1, 2, 2, 2],
        'direction': ['Centre', 'Haut-Gauche', 'Haut-Gauche', 'Centre', 'Droite', 'Bas', 'Droite'],
        'yaw': [0.0, -0.3, -0.35, 0.05, 0.4, 0.1, 0.35],
    })
    node = DfGroupByNode()

    res_mode = node.process({'table': df}, {'by': 'segment_id', 'agg': 'mode', 'cols': 'direction'})
    assert list(res_mode['table']['direction']) == ['Centre', 'Droite'] or res_mode['table'].loc[0, 'direction'] in ('Centre', 'Haut-Gauche')

    res_trans = node.process({'table': df}, {'by': 'segment_id', 'agg': 'transitions', 'cols': 'direction'})
    assert res_trans['table'].loc[0, 'direction'] == 'Centre → Haut-Gauche → Centre'
    assert res_trans['table'].loc[1, 'direction'] == 'Droite → Bas → Droite'

    res_dist = node.process({'table': df}, {'by': 'segment_id', 'agg': 'distribution', 'cols': 'direction'})
    d0 = json.loads(res_dist['table'].loc[0, 'direction'])
    assert d0['Centre'] == pytest.approx(0.5)
    assert d0['Haut-Gauche'] == pytest.approx(0.5)

    res_mean = node.process({'table': df}, {'by': 'segment_id', 'agg': 0, 'cols': ''})
    assert 'yaw' in res_mean['table'].columns

    # Weak-signal detection: Centre dominates both segments, but each has a singular rare excursion
    df_ws = pd.DataFrame({
        'segment_id': [1, 1, 1, 1, 2, 2, 2, 2],
        'direction': ['Centre', 'Centre', 'Centre', 'Haut-Gauche', 'Centre', 'Centre', 'Centre', 'Bas-Droite'],
    })
    res_ws_mode = node.process({'table': df_ws}, {'by': 'segment_id', 'agg': 'mode', 'cols': 'direction'})
    res_ws_peak = node.process({'table': df_ws}, {'by': 'segment_id', 'agg': 'singular_peak', 'cols': 'direction'})
    res_ws_rare = node.process({'table': df_ws}, {'by': 'segment_id', 'agg': 'rarest', 'cols': 'direction'})
    assert list(res_ws_mode['table']['direction']) == ['Centre', 'Centre']
    assert list(res_ws_peak['table']['direction']) == ['Haut-Gauche', 'Bas-Droite']
    assert list(res_ws_rare['table']['direction']) == ['Haut-Gauche', 'Bas-Droite']


def test_llm_inference_trigger_and_batch_mode(monkeypatch):
    node = LLMInferenceNode()
    calls = []

    def fake_invoke(provider, api_key, base_url, model, system, user_text, img_b64,
                    json_mode, temperature, max_tokens, timeout, thinking):
        calls.append(user_text)
        first_line = user_text.splitlines()[0]
        if 'souviens' in first_line:
            return '{"speech_type": "souvenir", "confidence": 0.9}', 25.0
        return '{"speech_type": "opinion", "confidence": 0.8}', 20.0

    monkeypatch.setattr(node, '_invoke_provider', fake_invoke)

    df = pd.DataFrame([
        {'segment_id': 1, 'text': "Je pense que oui", 'direction': 'Droite'},
        {'segment_id': 2, 'text': "Je m'en souviens bien", 'direction': 'Haut-Gauche'},
    ])
    params = {
        'run': False,
        'provider': 0,
        'model': 'dummy',
        'system_prompt': 'Analyze non-verbal cues.',
        'user_prompt': 'Text: {text}\nGaze: {direction}\nReturn JSON {"speech_type": "...", "confidence": 0.0}',
        'json_mode': True,
        'table_mode': 1,
        'context_window': 1,
    }

    # Trigger False -> idle
    out0 = node.process({'table': df, 'trigger': False}, params)
    assert out0['table'] is None
    assert len(calls) == 0

    # Rising edge trigger True -> runs batch once
    out1 = node.process({'table': df, 'trigger': True}, params)
    assert len(calls) == 2
    assert 'Surrounding rows:' in calls[0]
    assert 'Return JSON {"speech_type": "...", "confidence": 0.0}' in calls[0]
    assert out1['tokens'] == 45.0
    assert list(out1['table']['speech_type']) == ['opinion', 'souvenir']

    # Staying True does not re-trigger
    out2 = node.process({'table': df, 'trigger': True}, params)
    assert len(calls) == 2
    assert out2 is out1


def test_text_export_and_df_export_wire_triggers(tmp_path):
    txt_node = TextExportNode()
    txt_params = {'path': str(tmp_path), 'filename': 'analysis', 'format': 1, 'auto_timestamp': False}

    # Not triggered yet
    r0 = txt_node.process({'text': '# Report\nOK', 'trigger': False}, txt_params)
    assert r0['saved_path'] == ''

    # Rising edge writes markdown
    r1 = txt_node.process({'text': '# Report\nOK', 'trigger': True}, txt_params)
    assert os.path.isfile(r1['saved_path'])
    assert r1['saved_path'].endswith('.md')
    assert open(r1['saved_path'], encoding='utf-8').read() == '# Report\nOK'

    df_node = DfExportNode()
    csv_out = tmp_path / 'out.csv'
    df = pd.DataFrame([{'a': 1, 'b': 'x'}])
    df_node.process({'table': df, 'trigger': True}, {'path': str(csv_out), 'format': 0, 'save': 0})
    assert csv_out.is_file()


def test_df_plot_heatmaps_and_category_counts():
    from plugins.df_plot import DataFramePlotNode

    df = pd.DataFrame([
        {'yaw_deg': -15.0, 'pitch_deg': 12.0, 'direction': 'Haut-Gauche', 'speech_type': 'souvenir_visuel'},
        {'yaw_deg': -12.0, 'pitch_deg': 10.0, 'direction': 'Haut-Gauche', 'speech_type': 'souvenir_visuel'},
        {'yaw_deg': 18.0,  'pitch_deg': 1.0,  'direction': 'Droite',      'speech_type': 'opinion'},
        {'yaw_deg': 1.0,   'pitch_deg': -1.0, 'direction': 'Centre',      'speech_type': 'affirmation'},
    ])
    node = DataFramePlotNode()

    res_2d = node.process({'table': df}, {
        'chart_type': 7, 'x_col': 'yaw_deg', 'y_cols': 'pitch_deg',
        'grid_bins': 16, 'smooth_sigma': 1.0, 'colormap': 7,
    })
    assert res_2d['main'] is not None and res_2d['main'].ndim == 3

    res_mat = node.process({'table': df}, {
        'chart_type': 8, 'x_col': 'speech_type', 'y_cols': 'dominant_gaze' if 'dominant_gaze' in df else 'direction',
        'matrix_norm': 1, 'matrix_annot': True, 'colormap': 9,
    })
    assert res_mat['main'] is not None and res_mat['main'].ndim == 3

    res_bar = node.process({'table': df}, {
        'chart_type': 1, 'x_col': 'direction', 'y_cols': '__count__', 'colormap': 0,
    })
    assert res_bar['main'] is not None and res_bar['main'].ndim == 3

    res_bip = node.process({'table': df}, {
        'chart_type': 9,
        'x_col': 'speech_type',
        'y_cols': 'direction',
        'y_categories': 'Centre, Haut, Haut-Droite, Droite, Bas-Droite, Bas, Bas-Gauche, Gauche, Haut-Gauche',
        'colormap': 0,
    })
    assert res_bip['main'] is not None and res_bip['main'].ndim == 3


def test_two_phase_nonverbal_templates_end_to_end(tmp_path, monkeypatch):
    repo_root = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
    tpl1_path = os.path.join(repo_root, 'public', 'templates', 'nonverbal_record_gaze_srt.vn')
    tpl2_path = os.path.join(repo_root, 'public', 'templates', 'nonverbal_analyze_and_graphs.vn')
    manifest_path = os.path.join(repo_root, 'public', 'templates', 'manifest.json')

    tpl1 = json.loads(open(tpl1_path, encoding='utf-8').read())
    tpl2 = json.loads(open(tpl2_path, encoding='utf-8').read())
    manifest = json.loads(open(manifest_path, encoding='utf-8').read())
    files_in_manifest = {entry.get('file') for entry in manifest}
    assert 'nonverbal_record_gaze_srt.vn' in files_in_manifest
    assert 'nonverbal_analyze_and_graphs.vn' in files_in_manifest

    for tpl in (tpl1, tpl2):
        node_ids = {n['id'] for n in tpl['nodes']}
        for e in tpl['edges']:
            assert e['source'] in node_ids and e['target'] in node_ids

    vid_path = str(tmp_path / 'talk.mp4')
    _make_video(vid_path, n_frames=6, fps=3.0)  # frames at 0.0, 0.33, 0.66, 1.0, 1.33, 1.66s
    srt_path = tmp_path / 'talk.srt'
    srt_path.write_text(
        "1\n00:00:00,000 --> 00:00:00,900\nJe me souviens de ça.\n\n"
        "2\n00:00:01,000 --> 00:00:01,900\nÀ mon avis c'est juste.\n",
        encoding='utf-8',
    )
    raw_csv = str(tmp_path / 'gaze_frames.csv')
    final_csv = str(tmp_path / 'analyse_non_verbale_finale.csv')

    sys.path.insert(0, os.path.dirname(__file__))
    import vn_headless
    vn_headless.load_plugins([
        'core_sources', 'input_text_file', 'analysis_gaze', 'logic_python',
        'dict_builder', 'df_to_dataframe', 'df_collect', 'df_nodes',
        'ml_data_nodes', 'ml_plot_nodes', 'df_plot', 'plotter_pro', 'analytics',
        'llm_inference', 'output_text_export', 'core_outputs', 'core_utils', 'core_canvas',
    ])
    import registry

    def _build_runner(tpl):
        order = vn_headless._topo_order(tpl['nodes'], tpl['edges'])
        nodes_by_id = {n['id']: n for n in tpl['nodes']}
        edges_by_target = {}
        for e in tpl['edges']:
            edges_by_target.setdefault(e['target'], []).append(e)
        instances = {
            nid: registry.NODE_CLASS_REGISTRY[nodes_by_id[nid]['type']]()
            for nid in order
            if nodes_by_id[nid]['type'] not in vn_headless.CANVAS_ONLY
        }
        return order, nodes_by_id, edges_by_target, instances

    def _step(order, nodes_by_id, edges_by_target, instances):
        results = {}
        for nid in order:
            node = nodes_by_id[nid]
            if node['type'] in vn_headless.CANVAS_ONLY:
                continue
            ins = vn_headless._gather_inputs(nid, edges_by_target, results)
            ps = vn_headless._resolve_params(node, ins)
            out = instances[nid].process(ins, ps)
            results[nid] = out
            cmd = out.get('_command') if isinstance(out, dict) else None
            if cmd and cmd.get('type') == 'set_param':
                node['data']['params'].update(cmd.get('params', {}))
        return results

    # ── Phase 1: Recording template ──
    o1, n1, e1, i1 = _build_runner(tpl1)
    # Seg 1 (frames 0,1,2): Centre, Centre, Haut-Gauche; Seg 2 (frames 3,4,5): Centre, Centre, Droite
    gaze_seq = [(0.0, 0.0), (0.02, 0.02), (-0.35, 0.35), (0.0, 0.0), (-0.02, 0.01), (0.40, 0.0)]
    gaze_idx = {'i': 0}

    def fake_gaze(inputs, params):
        idx = min(gaze_idx['i'], len(gaze_seq) - 1)
        gaze_idx['i'] += 1
        yaw, pitch = gaze_seq[idx]
        return {'main': inputs.get('image'), 'gaze': {'yaw': yaw, 'pitch': pitch}, 'yaw': yaw, 'pitch': pitch}

    monkeypatch.setattr(i1['gaze-1'], 'process', fake_gaze)
    n1['src-movie']['data']['params'].update({'path': vid_path, 'playing': True})
    n1['src-srt']['data']['params'].update({'path': str(srt_path)})
    n1['export-raw']['data']['params'].update({'path': raw_csv})

    res1 = {}
    for _ in range(10):
        res1 = _step(o1, n1, e1, i1)
        if res1['src-movie'].get('ended'):
            break

    assert res1['src-movie']['ended'] is True
    assert res1['disp-heatmap']['main'] is not None
    assert os.path.isfile(raw_csv)
    raw_df = pd.read_csv(raw_csv)
    assert len(raw_df) == 6
    assert {'segment_id', 'time_s', 'direction', 'yaw_deg', 'pitch_deg'}.issubset(raw_df.columns)

    # ── Phase 2: Offline LLM + Multi-Graphs + Weak Signals template ──
    o2, n2, e2, i2 = _build_runner(tpl2)
    prompts_seen = []

    def fake_llm(provider, api_key, base_url, model, system, user_text, *args, **kwargs):
        prompts_seen.append(user_text)
        return (
            '{"speech_type": "souvenir_visuel", "gaze_speech_link": "aligne", '
            '"weak_signal_meaning": "micro-rappel visuel fugace", "confidence": 0.9}',
            15.0,
        )

    monkeypatch.setattr(i2['llm-analyze'], '_invoke_provider', fake_llm)

    n2['csv-raw']['data']['params'].update({'path': raw_csv})
    n2['src-srt']['data']['params'].update({'path': str(srt_path)})
    n2['llm-analyze']['data']['params'].update({'run': True})
    n2['export-csv']['data']['params'].update({'path': final_csv, 'save': 1})
    n2['export-json']['data']['params'].update({'path': str(tmp_path), 'auto_timestamp': False, 'save': 1})

    res2 = _step(o2, n2, e2, i2)

    assert res2['plot-heatmap-2d']['main'] is not None
    assert res2['plot-dir-bar']['main'] is not None
    assert res2['plot-timeline']['main'] is not None
    assert res2['plot-scatter']['main'] is not None
    assert res2['plot-amp-hist']['main'] is not None
    assert res2['plot-peak-scatter']['main'] is not None
    assert res2['plot-heatmap-matrix']['main'] is not None
    assert res2['plot-heatmap-weak']['main'] is not None
    assert res2['plot-bipartite-gaze-speech']['main'] is not None
    assert res2['plot-speech-bar']['main'] is not None
    assert res2['plot-rare-bar']['main'] is not None

    assert os.path.isfile(final_csv)
    final_df = pd.read_csv(final_csv)
    assert list(final_df['segment_id']) == [1, 2]
    assert list(final_df['dominant_gaze']) == ['Centre', 'Centre']
    assert list(final_df['rare_gaze']) == ['Haut-Gauche', 'Droite']
    assert list(final_df['has_weak_signal'].astype(str)) == ['True', 'True']
    assert all(p > 15.0 for p in final_df['peak_angle_deg'])
    assert list(final_df['speech_type']) == ['souvenir_visuel', 'souvenir_visuel']
    assert 'weak_signal_meaning' in final_df.columns
    assert 'Haut-Gauche' in prompts_seen[0] and 'Droite' in prompts_seen[1]
    assert os.path.isfile(tmp_path / 'analyse_non_verbale_finale.json')

