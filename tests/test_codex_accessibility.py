import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest import mock


PLUGIN_PATH = Path(r"C:\Users\willb\Documents\New project 2\addon\globalPlugins\codexAccessibility.py")


def _load_plugin_module():
	module_name = "codexAccessibility_test_module"
	if module_name in sys.modules:
		return sys.modules[module_name]

	api = types.ModuleType("api")
	api.getForegroundObject = lambda: types.SimpleNamespace(
		appModule=types.SimpleNamespace(appPath="C:\\Program Files\\Codex\\codex.exe"),
		windowHandle=1,
	)
	api.getFocusObject = lambda: None
	sys.modules["api"] = api

	globalPluginHandler = types.ModuleType("globalPluginHandler")
	globalPluginHandler.GlobalPlugin = type("GlobalPlugin", (), {})
	sys.modules["globalPluginHandler"] = globalPluginHandler

	keyboardHandler = types.ModuleType("keyboardHandler")
	keyboardHandler.KeyboardInputGesture = type(
		"KeyboardInputGesture",
		(),
		{"fromName": staticmethod(lambda _name: types.SimpleNamespace(send=lambda: None))},
	)
	sys.modules["keyboardHandler"] = keyboardHandler

	ui = types.ModuleType("ui")
	ui.message = lambda _text: None
	sys.modules["ui"] = ui

	winUser = types.ModuleType("winUser")
	winUser.WS_CAPTION = 1
	winUser.getWindowStyle = lambda _handle: 1
	winUser.setForegroundWindow = lambda _handle: None
	sys.modules["winUser"] = winUser

	wx = types.ModuleType("wx")
	wx.Dialog = type("Dialog", (), {})
	wx.DEFAULT_DIALOG_STYLE = 0
	wx.RESIZE_BORDER = 0
	wx.VERTICAL = 0
	wx.HORIZONTAL = 0
	wx.LB_SINGLE = 0
	wx.LB_NEEDED_SB = 0
	wx.BOTTOM = 0
	wx.EXPAND = 0
	wx.RIGHT = 0
	wx.LEFT = 0
	wx.ALL = 0
	wx.ID_CANCEL = 0
	wx.ID_OK = 1
	wx.EVT_LISTBOX = object()
	wx.EVT_LISTBOX_DCLICK = object()
	wx.EVT_KEY_DOWN = object()
	wx.EVT_BUTTON = object()
	wx.EVT_CHAR_HOOK = object()
	wx.EVT_ACTIVATE = object()
	wx.EVT_MENU = object()
	wx.CallLater = lambda *_args, **_kwargs: None
	wx.CallAfter = lambda *_args, **_kwargs: None
	wx.Menu = type("Menu", (), {})
	wx.BoxSizer = type("BoxSizer", (), {})
	wx.StaticText = type("StaticText", (), {})
	wx.ListBox = type("ListBox", (), {})
	wx.Button = type("Button", (), {})
	wx.DirDialog = type("DirDialog", (), {})
	sys.modules["wx"] = wx

	gui = types.ModuleType("gui")
	gui.mainFrame = object()
	sys.modules["gui"] = gui

	spec = importlib.util.spec_from_file_location(module_name, PLUGIN_PATH)
	module = importlib.util.module_from_spec(spec)
	sys.modules[module_name] = module
	spec.loader.exec_module(module)
	return module


class UsageLimitsTests(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.plugin = _load_plugin_module()

	def test_find_usage_windows_prefers_requested_durations(self):
		snapshot = {
			"primary": {"usedPercent": 66, "windowDurationMins": 300, "resetsAt": 1778121226},
			"secondary": {"usedPercent": 14, "windowDurationMins": 10080, "resetsAt": 1778611314},
		}

		windows = self.plugin._findUsageWindows(snapshot)

		self.assertEqual(windows["fiveHour"]["usedPercent"], 66)
		self.assertEqual(windows["weekly"]["usedPercent"], 14)

	def test_format_usage_summary_includes_partial_results(self):
		windows = {
			"fiveHour": {"usedPercent": 74, "windowDurationMins": 300, "resetsAt": 1778121226},
			"weekly": None,
		}
		with mock.patch.object(self.plugin, "_formatResetTime", return_value="9:20 PM"):
			message = self.plugin._formatUsageSummary(windows, None)

		self.assertIn("5-hour usage limit 26 percent remaining", message)
		self.assertIn("resets at 9:20 PM", message)
		self.assertIn("Weekly usage limit unavailable", message)

	def test_format_usage_summary_mentions_reached_limit(self):
		windows = {
			"fiveHour": {"usedPercent": 100, "windowDurationMins": 300, "resetsAt": None},
			"weekly": {"usedPercent": 14, "windowDurationMins": 10080, "resetsAt": None},
		}

		message = self.plugin._formatUsageSummary(windows, "rate_limit_reached")

		self.assertIn("5-hour limit reached", message)

	def test_format_reset_time_uses_full_date_for_weekly_window(self):
		text = self.plugin._formatResetTime(1778611314, self.plugin.WEEKLY_WINDOW_MINS)

		self.assertEqual(text, "Tuesday, May 12, 2026 12:41 PM")

	def test_read_rate_limits_prefers_bucket_map(self):
		response = {
			"rateLimits": {"primary": {"usedPercent": 1, "windowDurationMins": 300, "resetsAt": None}},
			"rateLimitsByLimitId": {
				"codex": {
					"primary": {"usedPercent": 66, "windowDurationMins": 300, "resetsAt": 1778121226},
					"secondary": {"usedPercent": 14, "windowDurationMins": 10080, "resetsAt": 1778611314},
					"rateLimitReachedType": None,
				}
			},
		}
		with mock.patch.object(self.plugin, "_requestAppServerRateLimits", return_value=response):
			snapshot = self.plugin._readRateLimitSnapshot()

		self.assertEqual(snapshot["primary"]["usedPercent"], 66)
		self.assertEqual(snapshot["secondary"]["usedPercent"], 14)

	def test_codex_cli_command_prefers_real_executable(self):
		with mock.patch.object(self.plugin.os.path, "isfile", side_effect=lambda path: path.endswith("codex.exe")):
			command = self.plugin._codexCliCommand()

		self.assertTrue(command[0].endswith("codex.exe"))

	def test_app_server_launch_uses_hidden_window_flags(self):
		fake_proc = mock.Mock()
		fake_proc.stdout = iter([])
		fake_proc.stdin = mock.Mock()
		fake_proc.stderr = mock.Mock()
		with mock.patch.object(self.plugin.subprocess, "Popen", return_value=fake_proc) as popen:
			with mock.patch.object(self.plugin, "_awaitResponse", side_effect=RuntimeError("stop after launch")):
				with self.assertRaises(RuntimeError):
					self.plugin._runAppServerRequest("account/rateLimits/read")

		kwargs = popen.call_args.kwargs
		self.assertEqual(kwargs["creationflags"], self.plugin._subprocessCreationFlags())
		self.assertIsNotNone(kwargs["startupinfo"])

	def test_usage_script_does_not_require_foreground_focus(self):
		messages = []
		plugin_instance = self.plugin.GlobalPlugin()
		with mock.patch.object(plugin_instance, "_requireCodex", return_value=False):
			with mock.patch.object(self.plugin, "_readUsageSummary", return_value="summary ready"):
				with mock.patch.object(self.plugin.ui, "message", side_effect=messages.append):
					plugin_instance.script_reportCodexUsageLimits(None)

		self.assertEqual(messages, ["summary ready"])

	def test_new_chat_uses_codex_url_for_selected_project(self):
		messages = []
		dialog = types.SimpleNamespace(
			_selectedProject=lambda: {"path": r"C:\Work\Project One", "name": "Project One"},
			EndModal=mock.Mock(),
		)
		with mock.patch.object(self.plugin, "_setActiveProjectRoot", return_value=True) as setRoot:
			with mock.patch.object(self.plugin, "_launchCodexUrl", return_value=True) as launchUrl:
				with mock.patch.object(self.plugin.ui, "message", side_effect=messages.append):
					self.plugin._ProjectThreadDialog._onNewChat(dialog, None)

		setRoot.assert_called_once_with(r"C:\Work\Project One")
		launchUrl.assert_called_once_with("codex://new?path=C%3A%5CWork%5CProject%20One")
		dialog.EndModal.assert_called_once_with(self.plugin.wx.ID_OK)
		self.assertEqual(messages, ["Starting a new chat in Project One"])


if __name__ == "__main__":
	unittest.main()
