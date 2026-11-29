from src.domain.evaluation import analyze
from src.domain.fixtures import demo_rows


def _blind_setup():
    rows = demo_rows()
    blind = {'V-100-03', 'V-150-02'}
    return rows, blind


def test_both_models_produce_finite_results():
    rows, blind = _blind_setup()
    for model_key in ('lof', 'iforest'):
        result = analyze(rows, {'model': model_key}, frozenset(blind))
        assert result['details']['model'] == model_key
        assert result['items'], '非盲测 candidate 必须有判定'
        assert result['blind_items'], '盲测 candidate 必须评分但单独存放'
        assert {item['vise_id'] for item in result['blind_items']} == blind
        assert all(item['blind'] for item in result['blind_items'])
        assert not any(item['blind'] for item in result['items'])


def test_blind_vises_excluded_from_fit_and_calibration_pools():
    rows, blind = _blind_setup()
    result = analyze(rows, {'model': 'lof'}, frozenset(blind))
    full = analyze(rows, {'model': 'lof'}, frozenset())
    for family_block in result['details']['families']:
        full_block = next(block for block in full['details']['families']
                          if block['family'] == family_block['family'])
        assert family_block['excluded_blind_vises']
        assert family_block['baseline_readings'] <= full_block['baseline_readings']
        assert family_block['calibration_readings'] <= full_block['calibration_readings']
        # 盲测台钳历史读数确实存在于原台账，证明是被剔除而不是本来就没有。
        assert any(
            row['vise_id'] in blind and row['split'] in ('baseline', 'calibration')
            and row['family'] == family_block['family']
            for row in rows
        )


def test_visible_metrics_exclude_blind_counts():
    rows, blind = _blind_setup()
    result = analyze(rows, {'model': 'lof'}, frozenset(blind))
    assert result['metrics']['candidate_count'] == len(result['items'])
    assert result['blind_metrics']['candidate_count'] == len(result['blind_items'])
    assert result['metrics']['candidate_count'] + result['blind_metrics']['candidate_count'] == 7
    assert result['metrics']['flagged_count'] == sum(item['flagged'] for item in result['items'])
    assert result['blind_metrics']['flagged_count'] == sum(item['flagged'] for item in result['blind_items'])


def test_unknown_model_rejected():
    import pytest
    rows, blind = _blind_setup()
    with pytest.raises(ValueError):
        analyze(rows, {'model': 'magic'}, frozenset(blind))
