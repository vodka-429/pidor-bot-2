"""Tests for game configuration module."""
import json
import os
import pytest
import tempfile
from unittest.mock import patch

from bot.handlers.game.config import (
    GameConstants,
    ChatConfig,
    GlobalConfig,
    get_config,
    get_enabled_chats,
    get_test_chat_id,
    is_test_chat,
    _load_global_config,
    _get_global_config
)


def test_random_start_is_opt_in_per_chat(tmp_path, monkeypatch, reset_global_config):
    path = tmp_path / 'game-config.json'
    path.write_text(json.dumps({
        'enabled_chats': [-1003932067905, -1001392307997, -1002189152002, -1003671793100],
        'chat_overrides': {
            '-1003932067905': {'random_start_enabled': True},
            '-1001392307997': {'random_start_enabled': True},
        },
    }))
    monkeypatch.setenv('GAME_CONFIG_PATH', str(path))
    assert get_config(-1003932067905).constants.random_start_enabled
    assert get_config(-1001392307997).constants.random_start_enabled
    assert not get_config(-1002189152002).constants.random_start_enabled
    assert not get_config(-1003671793100).constants.random_start_enabled
    assert not get_config(-100999).constants.random_start_enabled


def test_double_chance_price_step_default_and_override(tmp_path, monkeypatch, reset_global_config):
    assert GameConstants().double_chance_price_step == 0
    path = tmp_path / 'game-config.json'
    path.write_text(json.dumps({
        'enabled_chats': [-1003932067905, -1001392307997, -1002189152002],
        'defaults': {'double_chance_price_step': 0},
        'chat_overrides': {
            '-1003932067905': {'double_chance_price_step': 4},
            '-1001392307997': {'double_chance_price_step': 4},
        },
    }))
    monkeypatch.setenv('GAME_CONFIG_PATH', str(path))
    assert get_config(-1003932067905).constants.double_chance_price_step == 4
    assert get_config(-1001392307997).constants.double_chance_price_step == 4
    assert get_config(-1002189152002).constants.double_chance_price_step == 0
    assert get_config(-100999).constants.double_chance_price_step == 0


def test_deposit_defaults_and_chat_overrides(tmp_path, monkeypatch, reset_global_config):
    assert GameConstants().deposit_enabled is False
    assert GameConstants().deposit_max_amount == 200
    path = tmp_path / 'game-config.json'
    path.write_text(json.dumps({
        'enabled_chats': [-1003932067905, -1001392307997],
        'chat_overrides': {
            '-1003932067905': {'deposit_enabled': True, 'deposit_max_amount': 150},
        },
    }))
    monkeypatch.setenv('GAME_CONFIG_PATH', str(path))
    test_chat = get_config(-1003932067905).constants
    assert test_chat.deposit_enabled is True
    assert test_chat.deposit_max_amount == 150
    other_chat = get_config(-1001392307997).constants
    assert other_chat.deposit_enabled is False
    assert other_chat.deposit_max_amount == 200
    assert get_config(-100999).constants.deposit_enabled is False


def test_deposit_defaults_from_config_file(tmp_path, monkeypatch, reset_global_config):
    path = tmp_path / 'game-config.json'
    path.write_text(json.dumps({
        'enabled_chats': [-1001],
        'defaults': {'deposit_enabled': True, 'deposit_max_amount': 120},
    }))
    monkeypatch.setenv('GAME_CONFIG_PATH', str(path))
    constants = get_config(-1001).constants
    assert (constants.deposit_enabled, constants.deposit_max_amount) == (True, 120)


def test_bot_username_aliases_defaults_and_chat_overrides(tmp_path, monkeypatch, reset_global_config):
    assert GameConstants().bot_username_aliases == []
    path = tmp_path / 'game-config.json'
    path.write_text(json.dumps({
        'defaults': {'bot_username_aliases': ['DefaultAliasAi']},
        'chat_overrides': {
            '-123': {'bot_username_aliases': ['@TestAliasGame']},
            '-456': {'bot_username_aliases': []},
        },
    }))
    monkeypatch.setenv('GAME_CONFIG_PATH', str(path))

    overrides = get_config(-123).constants.bot_username_aliases
    assert overrides == ['@TestAliasGame']
    overrides.append('UnrelatedAliasAi')
    assert get_config(-123).constants.bot_username_aliases == ['@TestAliasGame']
    assert get_config(-456).constants.bot_username_aliases == []
    defaults = get_config(-789).constants.bot_username_aliases
    assert defaults == ['DefaultAliasAi']
    defaults.append('UnrelatedAliasAi')
    assert get_config(-789).constants.bot_username_aliases == ['DefaultAliasAi']


@pytest.fixture
def temp_config_file():
    """Create a temporary config file for testing."""
    config_data = {
        "enabled_chats": [-1001392307997, -4608252738, -1002189152002],
        "test_chat_id": -4608252738,
        "chat_migrations": {"-123": -100123},
        "defaults": {
            "immunity_price": 10,
            "coins_per_win": 4
        },
        "chat_overrides": {
            "-4608252738": {
                "immunity_price": 5,
                "max_missed_days_for_final_voting": 100
            },
            "-1001392307997": {
                "reroll_enabled": False,
                "transfer_enabled": False
            }
        }
    }

    with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
        json.dump(config_data, f)
        temp_path = f.name

    yield temp_path

    # Cleanup
    if os.path.exists(temp_path):
        os.unlink(temp_path)


@pytest.fixture
def reset_global_config():
    """Reset global config before and after each test."""
    import bot.handlers.game.config as config_module
    original_config = config_module._global_config
    config_module._global_config = None
    yield
    config_module._global_config = original_config


@pytest.mark.unit
def test_game_constants_defaults():
    """Test GameConstants has correct default values."""
    constants = GameConstants()

    # Цены
    assert constants.immunity_price == 10
    assert constants.double_chance_price == 8
    assert constants.prediction_price == 3
    assert constants.reroll_price == 15

    # Награды
    assert constants.coins_per_win == 5
    assert constants.coins_per_command == 1
    assert constants.self_pidor_multiplier == 2
    assert constants.prediction_reward == 30
    assert constants.give_coins_amount == 1
    assert constants.give_coins_winner_amount == 2

    # Лимиты
    assert constants.max_missed_days_for_final_voting == 10
    assert constants.immunity_cooldown_days == 7
    assert constants.transfer_min_amount == 2

    # Таймауты
    assert constants.game_result_time_delay == 2
    assert constants.reroll_timeout_minutes == 5

    # Feature flags
    assert constants.reroll_enabled is True
    assert constants.transfer_enabled is True
    assert constants.prediction_enabled is True
    assert constants.immunity_enabled is True
    assert constants.double_chance_enabled is True
    assert constants.give_coins_enabled is True
    assert constants.coin_rain_enabled is False
    assert constants.custom_phrase_enabled is False
    assert constants.telegram_title_enabled is False
    assert constants.changelog_enabled is False
    assert constants.coin_rain_price == 40
    assert constants.custom_phrase_price == 40
    assert constants.telegram_title_price == 80


@pytest.mark.unit
def test_chat_config_defaults():
    """Test ChatConfig has correct default values."""
    config = ChatConfig(chat_id=123)

    assert config.chat_id == 123
    assert config.enabled is True
    assert config.is_test is False
    assert isinstance(config.constants, GameConstants)


@pytest.mark.unit
def test_global_config_defaults():
    """Test GlobalConfig has correct default values."""
    config = GlobalConfig()

    assert config.enabled_chats == []
    assert config.test_chat_id is None
    assert isinstance(config.defaults, GameConstants)
    assert config.chat_overrides == {}
    assert config.chat_migrations == {}


@pytest.mark.unit
def test_load_global_config_from_file(temp_config_file, reset_global_config):
    """Test loading config from file."""
    with patch.dict(os.environ, {'GAME_CONFIG_PATH': temp_config_file}):
        config = _load_global_config()

        assert config.enabled_chats == [-1001392307997, -4608252738, -1002189152002]
        assert config.test_chat_id == -4608252738
        assert config.chat_migrations == {-123: -100123}
        assert config.defaults.immunity_price == 10
        assert config.defaults.coins_per_win == 4
        assert -4608252738 in config.chat_overrides
        assert config.chat_overrides[-4608252738]['immunity_price'] == 5


@pytest.mark.unit
def test_load_global_config_no_file(reset_global_config):
    """Test loading config when file doesn't exist."""
    with patch.dict(os.environ, {'GAME_CONFIG_PATH': '/nonexistent/path.json'}):
        config = _load_global_config()

        # Should return empty config
        assert config.enabled_chats == []
        assert config.test_chat_id is None
        assert config.chat_overrides == {}


@pytest.mark.unit
def test_load_global_config_no_path(reset_global_config):
    """Test loading config when path is not set."""
    with patch.dict(os.environ, {}, clear=True):
        config = _load_global_config()

        # Should return empty config
        assert config.enabled_chats == []
        assert config.test_chat_id is None


@pytest.mark.unit
def test_get_config_with_overrides(temp_config_file, reset_global_config):
    """Test get_config applies chat-specific overrides."""
    with patch.dict(os.environ, {'GAME_CONFIG_PATH': temp_config_file}):
        # Test chat with overrides
        config = get_config(-4608252738)

        assert config.chat_id == -4608252738
        assert config.enabled is True
        assert config.is_test is True
        assert config.constants.immunity_price == 5  # Overridden
        assert config.constants.max_missed_days_for_final_voting == 100  # Overridden
        assert config.constants.coins_per_win == 4  # Default


@pytest.mark.unit
def test_get_config_without_overrides(temp_config_file, reset_global_config):
    """Test get_config returns defaults when no overrides."""
    with patch.dict(os.environ, {'GAME_CONFIG_PATH': temp_config_file}):
        # Test chat without overrides
        config = get_config(-1002189152002)

        assert config.chat_id == -1002189152002
        assert config.enabled is True
        assert config.is_test is False
        assert config.constants.immunity_price == 10  # Default
        assert config.constants.max_missed_days_for_final_voting == 10  # Default


@pytest.mark.unit
def test_get_config_feature_flags(temp_config_file, reset_global_config):
    """Test get_config applies feature flag overrides."""
    with patch.dict(os.environ, {'GAME_CONFIG_PATH': temp_config_file}):
        # Test chat with disabled features
        config = get_config(-1001392307997)

        assert config.constants.reroll_enabled is False  # Overridden
        assert config.constants.transfer_enabled is False  # Overridden
        assert config.constants.prediction_enabled is True  # Default


@pytest.mark.unit
def test_get_config_not_enabled_chat(temp_config_file, reset_global_config):
    """Test get_config for chat not in enabled_chats."""
    with patch.dict(os.environ, {'GAME_CONFIG_PATH': temp_config_file}):
        config = get_config(999999)

        assert config.chat_id == 999999
        assert config.enabled is False  # Not in enabled_chats
        assert config.is_test is False


@pytest.mark.unit
def test_get_enabled_chats(temp_config_file, reset_global_config):
    """Test get_enabled_chats returns correct list."""
    with patch.dict(os.environ, {'GAME_CONFIG_PATH': temp_config_file}):
        chats = get_enabled_chats()

        assert chats == [-1001392307997, -4608252738, -1002189152002]


@pytest.mark.unit
def test_get_enabled_chats_empty(reset_global_config):
    """Test get_enabled_chats returns empty list when no config."""
    with patch.dict(os.environ, {}, clear=True):
        chats = get_enabled_chats()

        assert chats == []


@pytest.mark.unit
def test_get_test_chat_id(temp_config_file, reset_global_config):
    """Test get_test_chat_id returns correct ID."""
    with patch.dict(os.environ, {'GAME_CONFIG_PATH': temp_config_file}):
        test_id = get_test_chat_id()

        assert test_id == -4608252738


@pytest.mark.unit
def test_get_test_chat_id_none(reset_global_config):
    """Test get_test_chat_id returns None when not set."""
    with patch.dict(os.environ, {}, clear=True):
        test_id = get_test_chat_id()

        assert test_id is None


@pytest.mark.unit
def test_is_test_chat_true(temp_config_file, reset_global_config):
    """Test is_test_chat returns True for test chat."""
    with patch.dict(os.environ, {'GAME_CONFIG_PATH': temp_config_file}):
        assert is_test_chat(-4608252738) is True


@pytest.mark.unit
def test_is_test_chat_false(temp_config_file, reset_global_config):
    """Test is_test_chat returns False for non-test chat."""
    with patch.dict(os.environ, {'GAME_CONFIG_PATH': temp_config_file}):
        assert is_test_chat(-1001392307997) is False
        assert is_test_chat(999999) is False


@pytest.mark.unit
def test_is_test_chat_no_test_chat_set(reset_global_config):
    """Test is_test_chat returns False when no test chat is set."""
    with patch.dict(os.environ, {}, clear=True):
        assert is_test_chat(-4608252738) is False


@pytest.mark.unit
def test_config_caching(temp_config_file, reset_global_config):
    """Test that global config is cached after first load."""
    with patch.dict(os.environ, {'GAME_CONFIG_PATH': temp_config_file}):
        # First call loads config
        config1 = _get_global_config()

        # Second call should return same instance
        config2 = _get_global_config()

        assert config1 is config2


@pytest.mark.unit
def test_all_features_enabled_by_default(reset_global_config):
    """Test legacy defaults and opt-in defaults for pilot features."""
    with patch.dict(os.environ, {}, clear=True):
        config = get_config(123)

        assert config.constants.reroll_enabled is True
        assert config.constants.transfer_enabled is True
        assert config.constants.prediction_enabled is True
        assert config.constants.immunity_enabled is True
        assert config.constants.double_chance_enabled is True
        assert config.constants.give_coins_enabled is True
        assert config.constants.coin_rain_enabled is False
        assert config.constants.custom_phrase_enabled is False
        assert config.constants.telegram_title_enabled is False
        assert config.constants.changelog_enabled is False


@pytest.mark.unit
def test_feature_flag_disable_reroll(temp_config_file, reset_global_config):
    """Test disabling reroll feature for specific chat."""
    with patch.dict(os.environ, {'GAME_CONFIG_PATH': temp_config_file}):
        config = get_config(-1001392307997)

        assert config.constants.reroll_enabled is False


@pytest.mark.unit
def test_feature_flag_disable_transfer(temp_config_file, reset_global_config):
    """Test disabling transfer feature for specific chat."""
    with patch.dict(os.environ, {'GAME_CONFIG_PATH': temp_config_file}):
        config = get_config(-1001392307997)

        assert config.constants.transfer_enabled is False


@pytest.mark.unit
def test_feature_flag_disable_all_shop_features():
    """Test disabling all shop features for a chat."""
    config_data = {
        "enabled_chats": [123],
        "test_chat_id": None,
        "defaults": {},
        "chat_overrides": {
            "123": {
                "reroll_enabled": False,
                "transfer_enabled": False,
                "prediction_enabled": False,
                "immunity_enabled": False,
                "double_chance_enabled": False,
                "give_coins_enabled": False
            }
        }
    }

    with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
        json.dump(config_data, f)
        temp_path = f.name

    try:
        import bot.handlers.game.config as config_module
        config_module._global_config = None

        with patch.dict(os.environ, {'GAME_CONFIG_PATH': temp_path}):
            config = get_config(123)

            assert config.constants.reroll_enabled is False
            assert config.constants.transfer_enabled is False
            assert config.constants.prediction_enabled is False
            assert config.constants.immunity_enabled is False
            assert config.constants.double_chance_enabled is False
            assert config.constants.give_coins_enabled is False
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)
        config_module._global_config = None


ROULETTE_OVERRIDES = {
    'roulette_enabled': True,
    'roulette_same_day': True,
    'roulette_tables_per_day': 2,
    'roulette_open_window_minutes': 30,
    'roulette_chips': [1, 3],
    'roulette_default_chip': 3,
    'roulette_number_max_per_player': 4,
    'roulette_player_max_per_table': 40,
    'roulette_reserve_max_percent': 30,
}


def test_roulette_defaults():
    constants = GameConstants()
    assert constants.roulette_enabled is False
    assert constants.roulette_same_day is False
    assert constants.roulette_tables_per_day == 1
    assert constants.roulette_open_window_minutes is None
    assert constants.roulette_chips == [2, 5, 10, 20]
    assert constants.roulette_default_chip == 5
    assert constants.roulette_number_max_per_player == 5
    assert constants.roulette_player_max_per_table == 50
    assert constants.roulette_reserve_max_percent == 50
    assert GameConstants().roulette_chips is not constants.roulette_chips


def test_roulette_chat_overrides_apply_for_every_key(tmp_path, monkeypatch, reset_global_config):
    path = tmp_path / 'game-config.json'
    path.write_text(json.dumps({
        'enabled_chats': [-1003932067905],
        'chat_overrides': {'-1003932067905': ROULETTE_OVERRIDES},
    }))
    monkeypatch.setenv('GAME_CONFIG_PATH', str(path))
    constants = get_config(-1003932067905).constants
    for key, value in ROULETTE_OVERRIDES.items():
        assert getattr(constants, key) == value, key
    other = get_config(-100999).constants
    assert other.roulette_enabled is False
    assert other.roulette_chips == [2, 5, 10, 20]


def test_roulette_defaults_from_config_file(tmp_path, monkeypatch, reset_global_config):
    path = tmp_path / 'game-config.json'
    path.write_text(json.dumps({'enabled_chats': [-1001], 'defaults': ROULETTE_OVERRIDES}))
    monkeypatch.setenv('GAME_CONFIG_PATH', str(path))
    constants = get_config(-1001).constants
    for key, value in ROULETTE_OVERRIDES.items():
        assert getattr(constants, key) == value, key
    constants.roulette_chips.append(99)
    assert get_config(-1001).constants.roulette_chips == [1, 3]


def test_example_config_has_all_roulette_keys():
    with open(os.path.join(os.path.dirname(__file__), '..', '..', '..', 'game_config.example.json')) as f:
        defaults = json.load(f)['defaults']
    for key in ROULETTE_OVERRIDES:
        assert key in defaults, key
