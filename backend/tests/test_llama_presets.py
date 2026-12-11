"""llama/presets.ini is not code, but a wrong line in it costs VRAM silently."""

import configparser
from pathlib import Path

PRESETS = Path(__file__).resolve().parents[2] / 'llama' / 'presets.ini'


def _presets():
    parser = configparser.ConfigParser(interpolation=None, comment_prefixes=(';',))
    parser.read_string('[top]\n' + PRESETS.read_text())
    return {
        name: dict(parser[name])
        for name in parser.sections()
        if name not in ('top', '*')
    }


def test_cpu_only_presets_do_not_open_the_gpu():
    """n-gpu-layers = 0 alone still spends 372 MiB of [qwen36]'s margin."""
    cpu_only = {
        name: options
        for name, options in _presets().items()
        if options.get('n-gpu-layers') == '0'
    }
    assert cpu_only, 'expected at least one CPU-only preset'
    missing = [name for name, options in cpu_only.items() if options.get('device') != 'none']
    assert missing == []


def test_chat_preset_stays_on_the_gpu():
    options = _presets()['qwen36']
    assert options['n-gpu-layers'] == '999'
    assert 'device' not in options


def test_qwen4_keeps_its_ngram_table_off_the_card():
    """The 11.5 GB engram table is a lookup, and would never fit in VRAM."""
    options = _presets()['qwen4']
    assert options['n-gpu-layers'] == '999'
    assert options['override-tensor'] == 'per_layer_token_embd=CPU'
    assert int(options['n-cpu-moe']) >= 40


def test_no_two_presets_share_a_projector_path():
    """Unsloth names every tower mmproj-F16.gguf; a shared path is silently wrong.

    Two presets of the SAME weights may share one — [qwen4] and [qwen4-away] are
    settings of one model and are never loaded together. Different models may not."""
    owner: dict[str, str] = {}
    for name, options in _presets().items():
        if 'mmproj' not in options:
            continue
        model = options.get('model')
        assert owner.setdefault(options['mmproj'], model) == model, (
            f'{name} shares a projector with a different model')


def test_the_away_preset_is_the_home_preset_with_a_bigger_batch_and_nothing_else():
    presets = _presets()
    home, away = presets['qwen4'], presets['qwen4-away']
    differing = {k for k in home.keys() | away.keys() if home.get(k) != away.get(k)}
    assert differing == {'batch-size', 'ubatch-size'}
    assert int(away['ubatch-size']) > int(home['ubatch-size'])
    assert away['batch-size'] == away['ubatch-size']
    assert away['n-gpu-layers'] == '999' and away['override-tensor'] == 'per_layer_token_embd=CPU'
    assert int(away['n-cpu-moe']) >= 40


def test_batch_sizes_stay_within_what_was_measured_to_load_on_the_card():
    """2048 and 1792 fail with a CUDA OOM on the compute buffer, with the desktop
    apps closed; 1024 fails with them open. 512 (home) and 1536 (away, apps
    closed) are the measured ones."""
    presets = _presets()
    assert int(presets['qwen4']['ubatch-size']) <= 768
    assert int(presets['qwen4-away']['ubatch-size']) <= 1536
