"""Tests for the quit confirmation flow."""

from types import SimpleNamespace

import pytest

from tests.conftest import make_engine
from ui.confirm_quit_state import ConfirmQuitState


def _key_event(sym, mod=0):
    return SimpleNamespace(sym=sym, mod=mod)


class TestConfirmQuitState:
    def test_y_raises_system_exit(self):
        import tcod.event

        engine = make_engine()
        state = ConfirmQuitState()
        engine.push_state(state)
        with pytest.raises(SystemExit):
            state.ev_key(engine, _key_event(tcod.event.KeySym.y))

    def test_n_pops_state(self):
        import tcod.event

        engine = make_engine()
        engine.push_state(ConfirmQuitState())
        state = engine.current_state
        state.ev_key(engine, _key_event(tcod.event.KeySym.n))
        assert not isinstance(engine.current_state, ConfirmQuitState)

    def test_escape_pops_state(self):
        import tcod.event

        engine = make_engine()
        engine.push_state(ConfirmQuitState())
        state = engine.current_state
        state.ev_key(engine, _key_event(tcod.event.KeySym.ESCAPE))
        assert not isinstance(engine.current_state, ConfirmQuitState)

    def test_other_keys_consumed(self):
        import tcod.event

        engine = make_engine()
        state = ConfirmQuitState()
        engine.push_state(state)
        result = state.ev_key(engine, _key_event(tcod.event.KeySym.a))
        assert result is True
        assert isinstance(engine.current_state, ConfirmQuitState)


class TestConfirmQuitAbandon:
    def test_y_with_abandon_switches_to_game_over(self):
        import tcod.event

        from ui.game_over_state import GameOverState

        engine = make_engine()
        state = ConfirmQuitState(abandon=True)
        engine.push_state(state)
        state.ev_key(engine, _key_event(tcod.event.KeySym.y))
        assert isinstance(engine.current_state, GameOverState)

    def test_abandon_game_over_shows_abandoned_message(self):
        import tcod.event

        from ui.game_over_state import GameOverState

        engine = make_engine()
        state = ConfirmQuitState(abandon=True)
        engine.push_state(state)
        state.ev_key(engine, _key_event(tcod.event.KeySym.y))
        go_state = engine.current_state
        assert isinstance(go_state, GameOverState)
        assert go_state.title == "MISSION ABANDONED"
        assert not go_state.victory

    def test_abandon_does_not_raise_system_exit(self):
        import tcod.event

        engine = make_engine()
        state = ConfirmQuitState(abandon=True)
        engine.push_state(state)
        # Should NOT raise SystemExit
        state.ev_key(engine, _key_event(tcod.event.KeySym.y))


class TestConfirmQuitDialogText:
    def test_default_dialog_text(self):
        state = ConfirmQuitState()
        assert state.title == "Quit game?"
        assert state.confirm_label == "[Y] Yes, exit"

    def test_abandon_dialog_text(self):
        state = ConfirmQuitState(abandon=True)
        assert state.title == "Abandon mission?"
        assert state.confirm_label == "[Y] Yes, abandon"

    @staticmethod
    def _on_screen(state, on_quit=None) -> str:
        from tests.conftest import render_collecting

        engine = make_engine()
        engine.on_quit = on_quit
        engine.push_state(state)
        return "\n".join(text for _, _, text, _ in render_collecting(state, engine))

    def test_quitting_the_web_game_warns_that_the_save_is_deleted(self):
        """The server deletes the save on quit, so the dialog must say so, and how to keep it."""
        shown = self._on_screen(ConfirmQuitState(), on_quit=lambda: None)
        assert "Your save will be deleted permanently." in shown
        assert "To keep it, close this tab instead." in shown

    def test_quitting_the_desktop_game_warns_that_the_run_is_lost(self):
        """The desktop game keeps no saves: there is no save to delete and no tab to close."""
        shown = self._on_screen(ConfirmQuitState())
        assert "This run will be lost." in shown
        assert "save" not in shown and "tab" not in shown

    def test_abandoning_a_mission_warns_that_it_ends_the_run(self):
        assert "This ends the whole run, not just the mission." in self._on_screen(ConfirmQuitState(abandon=True))

    def test_abandoning_a_mission_does_not_mention_the_save(self):
        assert "save" not in self._on_screen(ConfirmQuitState(abandon=True), on_quit=lambda: None)


class TestOnQuit:
    def test_y_calls_on_quit_when_set(self):
        """When engine.on_quit is set, pressing Y calls it instead of raising SystemExit."""
        import tcod.event

        engine = make_engine()
        called = []
        engine.on_quit = lambda: called.append(True)
        state = ConfirmQuitState()
        engine.push_state(state)
        state.ev_key(engine, _key_event(tcod.event.KeySym.y))
        assert called == [True]

    def test_y_raises_system_exit_when_on_quit_is_none(self):
        """When engine.on_quit is None, pressing Y still raises SystemExit."""
        import tcod.event

        engine = make_engine()
        assert engine.on_quit is None
        state = ConfirmQuitState()
        engine.push_state(state)
        with pytest.raises(SystemExit):
            state.ev_key(engine, _key_event(tcod.event.KeySym.y))


class TestTacticalQuitBinding:
    def test_shift_q_pushes_confirm_quit(self):
        import tcod.event

        from ui.tactical_state import TacticalState

        engine = make_engine()
        tac = TacticalState()
        engine.push_state(tac)
        # Manually set up what on_enter would provide
        tac._layout = SimpleNamespace(
            viewport_w=60,
            viewport_h=42,
            stats_x=60,
            stats_w=20,
            log_y=42,
            log_h=8,
            map_w=60,
            map_h=42,
        )
        engine.player.drifting = False

        # Shift+Q should open quit confirmation
        tac.ev_key(engine, _key_event(tcod.event.KeySym.q, tcod.event.Modifier.LSHIFT))
        assert isinstance(engine.current_state, ConfirmQuitState)

    def test_lowercase_q_does_not_push_confirm_quit(self):
        import tcod.event

        from ui.tactical_state import TacticalState

        engine = make_engine()
        tac = TacticalState()
        engine.push_state(tac)
        tac._layout = SimpleNamespace(
            viewport_w=60,
            viewport_h=42,
            stats_x=60,
            stats_w=20,
            log_y=42,
            log_h=8,
            map_w=60,
            map_h=42,
        )
        engine.player.drifting = False

        tac.ev_key(engine, _key_event(tcod.event.KeySym.q, mod=0))
        assert not isinstance(engine.current_state, ConfirmQuitState)
