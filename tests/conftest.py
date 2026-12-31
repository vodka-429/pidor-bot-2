"""
Общие фикстуры для тестирования игровых команд
"""
import pytest
from unittest.mock import MagicMock, Mock, AsyncMock
from datetime import datetime


@pytest.fixture
def mock_db_session():
    """Мок сессии БД с основными методами"""
    session = MagicMock()
    session.query = MagicMock(return_value=session)
    session.filter_by = MagicMock(return_value=session)
    session.one_or_none = MagicMock(return_value=None)
    session.add = MagicMock()
    session.commit = MagicMock()
    session.refresh = MagicMock()
    session.exec = MagicMock(return_value=session)
    session.all = MagicMock(return_value=[])
    session.one = MagicMock()
    return session


@pytest.fixture
def mock_tg_user():
    """Мок пользователя Telegram"""
    user = MagicMock()
    user.id = 1
    user.tg_id = 123456789
    user.username = "testuser"
    user.first_name = "Test"
    user.last_name = "User"
    user.full_username = MagicMock(return_value="@testuser")
    return user


@pytest.fixture
def mock_game(mock_db_session):
    """Мок объекта Game"""
    game = MagicMock()
    game.id = 1
    game.chat_id = 987654321
    game.players = []
    game.results = MagicMock()
    game.results.append = MagicMock()
    return game


@pytest.fixture
def mock_update():
    """Мок объекта Update от telegram"""
    update = MagicMock()
    update.effective_chat = MagicMock()
    update.effective_chat.id = 987654321
    update.effective_chat.send_message = AsyncMock()
    update.effective_message = MagicMock()
    update.effective_message.reply_markdown_v2 = AsyncMock()
    update.message = MagicMock()
    update.message.reply_markdown_v2 = AsyncMock()
    update.message.from_user = MagicMock()
    update.message.from_user.name = "TestUser"
    update.message.text = "/pidor"
    return update


@pytest.fixture
def mock_context(mock_db_session, mock_tg_user):
    """Мок контекста с db_session и tg_user"""
    context = MagicMock()
    context.db_session = mock_db_session
    context.tg_user = mock_tg_user
    context.game = None
    # Инициализируем bot_data для поддержки chat_whitelist проверки
    context.bot_data = {'chat_whitelist': None}  # None = нет ограничений (все чаты разрешены)
    # Мокируем bot с async методами
    context.bot = MagicMock()
    context.bot.send_message = AsyncMock()
    context.bot.get_chat_member = AsyncMock()
    return context


@pytest.fixture
def sample_players():
    """Список тестовых игроков"""
    from bot.app.models import TGUser
    players = []
    for i in range(1, 4):
        # Создаём реальные объекты TGUser вместо MagicMock
        # чтобы full_username() возвращал строку
        player = TGUser(
            id=i,
            tg_id=100000000 + i,
            username=f"player{i}",
            first_name="Player",
            last_name=f"Number{i}"
        )
        players.append(player)
    return players


@pytest.fixture(autouse=True)
def mock_achievement_user_relationship(mock_context):
    """При db_session.add(UserAchievement) автоматически ставит .user из game.players."""
    from bot.app.models import UserAchievement

    original_side_effect = mock_context.db_session.add.side_effect

    def add_with_user(obj):
        if isinstance(obj, UserAchievement) and obj.user is None:
            players = mock_context.game.players if mock_context.game else []
            player_map = {p.id: p for p in players}
            obj.user = player_map.get(obj.user_id)
        if original_side_effect:
            return original_side_effect(obj)

    mock_context.db_session.add.side_effect = add_with_user


@pytest.fixture(autouse=True)
def mock_membership_checks(request, mocker, mock_context):
    """Автоматически мокирует get_active_players и get_deactivated_player_ids для всех тестов,
    кроме test_membership_service. get_active_players возвращает mock_context.game.players."""
    if any(name in request.node.nodeid for name in ['test_membership_service', 'test_draw_schedule', 'test_jail', 'test_bank_party']):
        return
    mocker.patch(
        'bot.handlers.game.commands.get_active_players',
        side_effect=lambda db, game_id: mock_context.game.players if mock_context.game else [],
    )
    mocker.patch('bot.handlers.game.commands.get_deactivated_player_ids', return_value=set())
    mocker.patch('bot.handlers.game.voting_helpers.get_deactivated_player_ids', return_value=set())


@pytest.fixture(autouse=True)
def mock_shop_effects(request, mocker):
    """Автоматически мокирует get_or_create_player_effects для всех тестов, кроме test_shop_service.py и test_shop_integration.py и test_game_effects_service.py"""
    # Пропускаем автоматический мок для тестов, которые тестируют эту функцию или требуют кастомных моков
    skip_tests = [
        'test_shop_service', 'test_shop_integration', 'test_game_effects_service', 'test_draw_schedule', 'test_jail',
        'test_bank_party',
    ]
    if any(test_name in request.node.nodeid for test_name in skip_tests):
        return None

    mock_effect = MagicMock()
    mock_effect.immunity_until = None
    mock_effect.double_chance_until = None
    mock_effect.immunity_last_used = None
    # Патчим в обоих местах - в shop_service и в game_effects_service
    mocker.patch('bot.handlers.game.shop_service.get_or_create_player_effects', return_value=mock_effect)
    mocker.patch('bot.handlers.game.game_effects_service.get_or_create_player_effects', return_value=mock_effect)
    return mock_effect


@pytest.fixture(autouse=True)
def mock_credit_lookups(request, mocker):
    """
    Многие тесты мокают db.exec, а MagicMock истинный: без этого игрок выглядел бы должником.
    Во всех тестах, кроме тестов кредитов, кредитов нет.
    """
    if any(name in request.node.nodeid for name in ['test_credit_service', 'test_credit_handlers', 'test_debtor_tags', 'test_jail']):
        return
    service = 'bot.handlers.game.credit_service'
    mocker.patch(f'{service}.get_credit_block', return_value=None)
    mocker.patch(f'{service}.get_open_credit', return_value=None)
    mocker.patch(f'{service}.get_issued_total', return_value=0)
    mocker.patch(f'{service}.get_unmarked_debtor_ids', return_value=set())
    mocker.patch(f'{service}.settle_credits', return_value=[])
    mocker.patch(f'{service}.format_credits_block', return_value="")
    mocker.patch('bot.handlers.game.telegram_title_service.sync_status_tags', new_callable=AsyncMock)
    mocker.patch('bot.handlers.game.coin_service.get_open_credit_debts', return_value={})


@pytest.fixture(autouse=True)
def mock_jail_lookups(request, mocker):
    """
    Как и с кредитами: MagicMock-сессия выглядела бы действующим сроком.
    Во всех тестах, кроме тестов участка, никто не сидит и участкового нет.
    """
    if 'test_jail' in request.node.nodeid:
        return
    service = 'bot.handlers.game.jail_service'
    mocker.patch(f'{service}.get_active_sentence', return_value=None)
    mocker.patch(f'{service}.get_officer', return_value=None)
