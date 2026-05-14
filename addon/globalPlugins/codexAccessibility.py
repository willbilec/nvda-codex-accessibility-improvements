# Copyright (C) 2026 Will Bishop
# This file is covered by the GNU General Public License.

"""Global plugin for safer Codex accessibility helpers."""

from __future__ import annotations

from datetime import datetime
import json
import os
import queue
import subprocess
import tempfile
import threading
from urllib.parse import quote

import api
import globalPluginHandler
import keyboardHandler
import ui
import winUser
import wx

try:
	import gui
except ImportError:
	gui = None


CODEX_PROCESS_NAMES = {"codex.exe"}
CODEX_HOME = os.path.join(os.path.expanduser("~"), ".codex")
SESSIONS_DIR = os.path.join(CODEX_HOME, "sessions")
GLOBAL_STATE_PATH = os.path.join(CODEX_HOME, ".codex-global-state.json")
SESSION_INDEX_PATH = os.path.join(CODEX_HOME, "session_index.jsonl")
CODEX_EXECUTABLE_CACHE_PATH = os.path.join(CODEX_HOME, ".codex-executable-path.txt")
APP_SERVER_TIMEOUT_SECONDS = 10.0
FIVE_HOUR_WINDOW_MINS = 300
WEEKLY_WINDOW_MINS = 10080

MENU_SECTIONS = (
	("File", (("New chat", "control+n"), ("New window", "control+shift+n"), ("Close window", "alt+f4"))),
	("Edit", (("Undo", "control+z"), ("Redo", "control+y"), ("Cut", "control+x"), ("Copy", "control+c"), ("Paste", "control+v"), ("Select all", "control+a"))),
	("View", (("Reload", "control+r"), ("Zoom in", "control+="), ("Zoom out", "control+-"), ("Reset zoom", "control+0"), ("Toggle developer tools", "control+shift+i"))),
	("Window", (("Minimize", "alt+space,n"), ("Close", "alt+f4"))),
	("Help", (("No reliable Codex Help menu shortcuts are known yet", None),)),
)


def _codexCliCommand():
	vendorExe = os.path.join(
		os.path.expanduser("~"),
		"AppData",
		"Roaming",
		"npm",
		"node_modules",
		"@openai",
		"codex",
		"node_modules",
		"@openai",
		"codex-win32-x64",
		"vendor",
		"x86_64-pc-windows-msvc",
		"codex",
		"codex.exe",
	)
	if os.path.isfile(vendorExe):
		return [vendorExe]
	npmCodex = os.path.join(os.path.expanduser("~"), "AppData", "Roaming", "npm", "codex.cmd")
	if os.path.isfile(npmCodex):
		return [npmCodex]
	return ["codex"]


def _subprocessCreationFlags():
	return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _subprocessStartupInfo():
	startupInfoFactory = getattr(subprocess, "STARTUPINFO", None)
	useShowWindow = getattr(subprocess, "STARTF_USESHOWWINDOW", 0)
	showWindowHidden = getattr(subprocess, "SW_HIDE", 0)
	if startupInfoFactory is None:
		return None
	startupInfo = startupInfoFactory()
	startupInfo.dwFlags |= useShowWindow
	startupInfo.wShowWindow = showWindowHidden
	return startupInfo


def _isCodexForeground():
	try:
		appPath = api.getForegroundObject().appModule.appPath
	except Exception:
		return False
	return os.path.basename(appPath or "").lower() in CODEX_PROCESS_NAMES


def _latestSessionPath():
	if not os.path.isdir(SESSIONS_DIR):
		return None
	latestPath = None
	latestMtime = -1.0
	for root, _dirs, files in os.walk(SESSIONS_DIR):
		for name in files:
			if not name.endswith(".jsonl"):
				continue
			path = os.path.join(root, name)
			try:
				mtime = os.path.getmtime(path)
			except OSError:
				continue
			if mtime > latestMtime:
				latestPath = path
				latestMtime = mtime
	return latestPath


def _contentText(content):
	parts = []
	for item in content or []:
		if not isinstance(item, dict):
			continue
		text = item.get("text")
		if isinstance(text, str) and text.strip():
			parts.append(text.strip())
	return "\n\n".join(parts).strip()


def _loadTranscript():
	path = _latestSessionPath()
	if path is None:
		return None, []
	messages = []
	try:
		with open(path, "r", encoding="utf-8", errors="replace") as logFile:
			for line in logFile:
				try:
					record = json.loads(line)
				except ValueError:
					continue
				if record.get("type") != "response_item":
					continue
				payload = record.get("payload")
				if not isinstance(payload, dict) or payload.get("type") != "message":
					continue
				role = payload.get("role")
				if role not in ("user", "assistant", "system"):
					continue
				text = _contentText(payload.get("content"))
				if text:
					messages.append({"role": role, "text": text})
	except OSError:
		return path, []
	return path, messages


def _roleLabel(role):
	if role == "user":
		return "User message"
	if role == "assistant":
		return "Assistant message"
	if role == "system":
		return "System message"
	return "Message"


def _summarize(message, limit=1200):
	text = " ".join(message["text"].split())
	if len(text) > limit:
		text = text[:limit].rstrip() + "..."
	return "%s. %s" % (_roleLabel(message["role"]), text)


def _topLevelWindowHandle(obj=None):
	if obj is None:
		try:
			obj = api.getFocusObject()
		except Exception:
			obj = None
	while obj:
		windowHandle = getattr(obj, "windowHandle", None)
		if windowHandle:
			try:
				if winUser.getWindowStyle(windowHandle) & winUser.WS_CAPTION:
					return windowHandle
			except Exception:
				pass
		obj = getattr(obj, "parent", None)
	try:
		return api.getForegroundObject().windowHandle
	except Exception:
		return None


def _restoreCodexFocus(windowHandle):
	if not windowHandle:
		return
	try:
		winUser.setForegroundWindow(windowHandle)
	except Exception:
		pass


def _codexExecutablePath(appPath=None):
	def isDesktopAppPath(path):
		if not isinstance(path, str) or os.path.basename(path).lower() != "codex.exe":
			return False
		norm = os.path.normcase(path)
		return "windowsapps" in norm and os.sep + "app" + os.sep in norm and "localcache" not in norm

	candidates = []
	if isDesktopAppPath(appPath):
		candidates.append(appPath)
	else:
		try:
			foregroundAppPath = api.getForegroundObject().appModule.appPath
		except Exception:
			foregroundAppPath = None
		if isDesktopAppPath(foregroundAppPath):
			candidates.append(foregroundAppPath)
	try:
		with open(CODEX_EXECUTABLE_CACHE_PATH, "r", encoding="utf-8", errors="replace") as cacheFile:
			cachedPath = cacheFile.read().strip()
	except OSError:
		cachedPath = ""
	if isDesktopAppPath(cachedPath):
		candidates.append(cachedPath)
	programFiles = os.environ.get("ProgramFiles")
	if programFiles:
		windowsAppsDir = os.path.join(programFiles, "WindowsApps")
		if os.path.isdir(windowsAppsDir):
			try:
				for entry in os.scandir(windowsAppsDir):
					if not entry.is_dir():
						continue
					if not entry.name.startswith("OpenAI.Codex_"):
						continue
					candidates.append(os.path.join(entry.path, "app", "Codex.exe"))
			except OSError:
				pass
	for candidate in candidates:
		if isDesktopAppPath(candidate) and os.path.isfile(candidate):
			try:
				with open(CODEX_EXECUTABLE_CACHE_PATH, "w", encoding="utf-8") as cacheFile:
					cacheFile.write(candidate)
			except OSError:
				pass
			return candidate
	return None


def _launchCodex(args, appPath=None):
	exe = _codexExecutablePath(appPath)
	if not exe:
		return False
	try:
		subprocess.Popen([exe] + list(args), close_fds=True)
	except OSError:
		return False
	return True


def _launchCodexUrl(url):
	try:
		os.startfile(url)
	except OSError:
		return False
	return True


def _sendGesture(gestureName, itemName):
	try:
		for name in gestureName.split(","):
			keyboardHandler.KeyboardInputGesture.fromName(name).send()
	except Exception:
		ui.message("%s is unavailable" % itemName)


def _readJsonFile(path):
	try:
		with open(path, "r", encoding="utf-8", errors="replace") as jsonFile:
			return json.load(jsonFile)
	except (OSError, ValueError):
		return None


def _writeJsonFile(path, payload):
	folder = os.path.dirname(path)
	if folder:
		os.makedirs(folder, exist_ok=True)
	with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False, dir=folder, suffix=".tmp") as tempFile:
		json.dump(payload, tempFile, ensure_ascii=False, indent=2)
		tempFile.write("\n")
		tempPath = tempFile.name
	os.replace(tempPath, path)


def _normalizePath(path):
	return os.path.normcase(os.path.abspath(path))


def _pathWithin(candidate, root):
	try:
		common = os.path.commonpath([os.path.abspath(candidate), os.path.abspath(root)])
	except ValueError:
		return False
	return _normalizePath(common) == _normalizePath(root)


def _responseText(response):
	if not isinstance(response, dict):
		return None
	error = response.get("error")
	if isinstance(error, dict):
		message = error.get("message")
		if isinstance(message, str) and message.strip():
			return message.strip()
	return None


def _appServerInitializePayload():
	return {
		"clientInfo": {
			"name": "codexAccessibility",
			"title": "Codex Accessibility",
			"version": "0.1.15",
		},
		"capabilities": {
			"experimentalApi": False,
			"optOutNotificationMethods": [
				"thread/started",
				"thread/status/changed",
				"account/updated",
				"account/rateLimits/updated",
			],
		},
	}


def _awaitResponse(messages, responseId, timeoutSeconds):
	try:
		line = messages.get(timeout=timeoutSeconds)
	except queue.Empty:
		raise RuntimeError("Timed out waiting for Codex usage limits")
	try:
		payload = json.loads(line)
	except ValueError:
		raise RuntimeError("Received invalid response from Codex")
	if payload.get("id") != responseId:
		raise RuntimeError("Received unexpected response from Codex")
	if payload.get("error"):
		raise RuntimeError(_responseText(payload) or "Codex rejected the usage limits request")
	result = payload.get("result")
	if not isinstance(result, dict):
		raise RuntimeError("Codex did not return usage limits")
	return result


def _runAppServerRequest(method, params=None, timeoutSeconds=APP_SERVER_TIMEOUT_SECONDS):
	command = _codexCliCommand() + ["app-server", "--listen", "stdio://"]
	proc = None
	try:
		proc = subprocess.Popen(
			command,
			stdin=subprocess.PIPE,
			stdout=subprocess.PIPE,
			stderr=subprocess.PIPE,
			text=True,
			bufsize=1,
			close_fds=True,
			creationflags=_subprocessCreationFlags(),
			startupinfo=_subprocessStartupInfo(),
		)
	except OSError as e:
		raise RuntimeError("Could not start Codex app server") from e

	messages = queue.Queue()

	def reader():
		try:
			for line in proc.stdout:
				if line.strip():
					messages.put(line)
		finally:
			messages.put(None)

	thread = threading.Thread(target=reader, name="CodexAppServerReader")
	thread.daemon = True
	thread.start()

	request = {"jsonrpc": "2.0", "id": "2", "method": method}
	if params is not None:
		request["params"] = params
	else:
		request["params"] = None
	payloads = (
		{"jsonrpc": "2.0", "id": "1", "method": "initialize", "params": _appServerInitializePayload()},
		{"jsonrpc": "2.0", "method": "initialized", "params": {}},
		request,
	)
	try:
		for payload in payloads:
			proc.stdin.write(json.dumps(payload) + "\n")
			proc.stdin.flush()
		_awaitResponse(messages, "1", timeoutSeconds)
		return _awaitResponse(messages, "2", timeoutSeconds)
	finally:
		try:
			if proc.stdin:
				proc.stdin.close()
		except Exception:
			pass
		try:
			proc.terminate()
		except Exception:
			pass
		try:
			proc.wait(timeout=1.0)
		except Exception:
			try:
				proc.kill()
			except Exception:
				pass


def _requestAppServerRateLimits():
	return _runAppServerRequest("account/rateLimits/read")


def _chooseRateLimitSnapshot(payload):
	if not isinstance(payload, dict):
		return None
	byLimitId = payload.get("rateLimitsByLimitId")
	if isinstance(byLimitId, dict):
		for key in ("codex", "default"):
			snapshot = byLimitId.get(key)
			if isinstance(snapshot, dict):
				return snapshot
		for snapshot in byLimitId.values():
			if isinstance(snapshot, dict):
				return snapshot
	snapshot = payload.get("rateLimits")
	if isinstance(snapshot, dict):
		return snapshot
	return None


def _readRateLimitSnapshot():
	snapshot = _chooseRateLimitSnapshot(_requestAppServerRateLimits())
	if not isinstance(snapshot, dict):
		raise RuntimeError("Usage limits unavailable")
	return snapshot


def _findUsageWindows(snapshot):
	windows = {
		"fiveHour": None,
		"weekly": None,
	}
	if not isinstance(snapshot, dict):
		return windows
	for candidate in (snapshot.get("primary"), snapshot.get("secondary")):
		if not isinstance(candidate, dict):
			continue
		duration = candidate.get("windowDurationMins")
		if duration == FIVE_HOUR_WINDOW_MINS and windows["fiveHour"] is None:
			windows["fiveHour"] = candidate
		elif duration == WEEKLY_WINDOW_MINS and windows["weekly"] is None:
			windows["weekly"] = candidate
	return windows


def _formatResetTime(timestamp, durationMins=None):
	if not timestamp:
		return None
	try:
		moment = datetime.fromtimestamp(float(timestamp))
	except (OverflowError, TypeError, ValueError):
		return None
	if durationMins == WEEKLY_WINDOW_MINS:
		return moment.strftime("%A, %B %d, %Y %I:%M %p").replace(" 0", " ")
	return moment.strftime("%I:%M %p").lstrip("0")


def _formatWindowSummary(label, window):
	if not isinstance(window, dict):
		return "%s unavailable" % label
	usedPercent = window.get("usedPercent")
	if usedPercent is None:
		return "%s unavailable" % label
	remainingPercent = max(0, min(100, 100 - int(round(float(usedPercent)))))
	summary = "%s %s percent remaining" % (label, remainingPercent)
	resetText = _formatResetTime(window.get("resetsAt"), window.get("windowDurationMins"))
	if resetText:
		summary += ", resets at %s" % resetText
	return summary


def _formatUsageSummary(windows, reachedType):
	fiveHourText = _formatWindowSummary("5-hour usage limit", windows.get("fiveHour"))
	weeklyText = _formatWindowSummary("Weekly usage limit", windows.get("weekly"))
	parts = [fiveHourText, weeklyText]
	if reachedType == "rate_limit_reached":
		parts.append("5-hour limit reached")
	elif reachedType == "workspace_owner_credits_depleted":
		parts.append("Workspace owner credits depleted")
	elif reachedType == "workspace_member_credits_depleted":
		parts.append("Workspace member credits depleted")
	elif reachedType == "workspace_owner_usage_limit_reached":
		parts.append("Workspace owner usage limit reached")
	elif reachedType == "workspace_member_usage_limit_reached":
		parts.append("Workspace member usage limit reached")
	return ". ".join(parts) + "."


def _readUsageSummary():
	snapshot = _readRateLimitSnapshot()
	windows = _findUsageWindows(snapshot)
	if windows["fiveHour"] is None and windows["weekly"] is None:
		raise RuntimeError("Usage limits unavailable")
	return _formatUsageSummary(windows, snapshot.get("rateLimitReachedType"))


def _dedupePaths(paths):
	seen = set()
	result = []
	for path in paths or []:
		if not isinstance(path, str):
			continue
		norm = _normalizePath(path)
		if norm in seen:
			continue
		seen.add(norm)
		result.append(os.path.abspath(path))
	return result


def _projectDisplayName(path):
	base = os.path.basename(os.path.normpath(path)) or path
	parts = [part for part in base.split() if part]
	if len(parts) <= 3:
		return base
	return " ".join(parts[:3])


def _sessionIndexRecords():
	records = []
	try:
		with open(SESSION_INDEX_PATH, "r", encoding="utf-8", errors="replace") as indexFile:
			for line in indexFile:
				line = line.strip()
				if not line:
					continue
				try:
					record = json.loads(line)
				except ValueError:
					continue
				if isinstance(record, dict) and isinstance(record.get("id"), str):
					records.append(record)
	except OSError:
		return []
	return records


def _sessionCwdById():
	sessionCwds = {}
	if not os.path.isdir(SESSIONS_DIR):
		return sessionCwds
	for root, _dirs, files in os.walk(SESSIONS_DIR):
		for name in files:
			if not name.endswith(".jsonl"):
				continue
			path = os.path.join(root, name)
			try:
				with open(path, "r", encoding="utf-8", errors="replace") as sessionFile:
					firstLine = sessionFile.readline()
			except OSError:
				continue
			if not firstLine.strip():
				continue
			try:
				record = json.loads(firstLine)
			except ValueError:
				continue
			if record.get("type") != "session_meta":
				continue
			payload = record.get("payload")
			if not isinstance(payload, dict):
				continue
			sessionId = payload.get("id")
			cwd = payload.get("cwd")
			if isinstance(sessionId, str) and isinstance(cwd, str) and cwd.strip():
				sessionCwds[sessionId] = os.path.abspath(cwd)
	return sessionCwds


def _loadCodexProjects():
	state = _readJsonFile(GLOBAL_STATE_PATH) or {}
	persisted = state.get("electron-persisted-atom-state")
	if not isinstance(persisted, dict):
		persisted = {}
	projectOrder = _dedupePaths(state.get("project-order") or persisted.get("project-order") or [])
	activeRoots = _dedupePaths(state.get("active-workspace-roots") or persisted.get("active-workspace-roots") or [])
	if not projectOrder:
		projectOrder = _dedupePaths(state.get("electron-saved-workspace-roots") or [])

	allRoots = _dedupePaths(projectOrder + activeRoots)
	activeRoot = activeRoots[0] if activeRoots else (allRoots[0] if allRoots else None)

	projects = []
	threadsByRoot = {root: [] for root in allRoots}
	threadsById = _sessionCwdById()
	records = _sessionIndexRecords()
	for record in records:
		sessionId = record.get("id")
		if not isinstance(sessionId, str):
			continue
		cwd = threadsById.get(sessionId)
		if not cwd:
			continue
		root = None
		for candidate in allRoots:
			if _pathWithin(cwd, candidate):
				if root is None or len(candidate) > len(root):
					root = candidate
		if root is None:
			continue
		threadName = record.get("thread_name")
		if not isinstance(threadName, str) or not threadName.strip():
			threadName = "Thread %s" % sessionId[:8]
		updatedAt = record.get("updated_at")
		threadsByRoot.setdefault(root, []).append({
			"id": sessionId,
			"title": threadName.strip(),
			"updatedAt": updatedAt if isinstance(updatedAt, str) else "",
			"cwd": cwd,
		})

	for root in allRoots:
		threads = threadsByRoot.get(root, [])
		threads.sort(key=lambda item: item.get("updatedAt", ""), reverse=True)
		projects.append({
			"path": root,
			"name": _projectDisplayName(root),
			"threads": threads,
		})

	return {
		"projects": projects,
		"activeRoot": activeRoot,
	}


def _setActiveProjectRoot(root):
	state = _readJsonFile(GLOBAL_STATE_PATH)
	if not isinstance(state, dict):
		return False
	persisted = state.get("electron-persisted-atom-state")
	if not isinstance(persisted, dict):
		persisted = {}
		state["electron-persisted-atom-state"] = persisted
	projects = _dedupePaths(state.get("project-order") or persisted.get("project-order") or [])
	activeRoots = _dedupePaths(state.get("active-workspace-roots") or persisted.get("active-workspace-roots") or [])
	root = os.path.abspath(root)
	projects = [project for project in projects if _normalizePath(project) != _normalizePath(root)]
	projects.insert(0, root)
	activeRoots = [project for project in activeRoots if _normalizePath(project) != _normalizePath(root)]
	activeRoots.insert(0, root)
	state["project-order"] = projects
	state["active-workspace-roots"] = activeRoots
	state["electron-saved-workspace-roots"] = projects
	persisted["project-order"] = projects
	persisted["active-workspace-roots"] = activeRoots
	try:
		_writeJsonFile(GLOBAL_STATE_PATH, state)
	except OSError:
		return False
	return True


class _ProjectThreadDialog(wx.Dialog):
	def __init__(self, parent, windowHandle, codexPath=None):
		super(_ProjectThreadDialog, self).__init__(parent, title="Codex projects", style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
		self._windowHandle = windowHandle
		self._codexPath = codexPath
		self._projects = []
		self._selectedProjectPath = None
		self._buildUi()
		self._refreshProjects()

	def _buildUi(self):
		rootSizer = wx.BoxSizer(wx.VERTICAL)
		contentSizer = wx.BoxSizer(wx.HORIZONTAL)

		leftSizer = wx.BoxSizer(wx.VERTICAL)
		rightSizer = wx.BoxSizer(wx.VERTICAL)

		leftLabel = wx.StaticText(self, label="Projects")
		self.projectList = wx.ListBox(self, style=wx.LB_SINGLE | wx.LB_NEEDED_SB)
		self.projectList.SetName("Codex projects")
		self.projectList.Bind(wx.EVT_LISTBOX, self._onProjectSelected)
		self.projectList.Bind(wx.EVT_LISTBOX_DCLICK, self._onOpenProject)
		self.projectList.Bind(wx.EVT_KEY_DOWN, self._onProjectKeyDown)

		rightLabel = wx.StaticText(self, label="Threads")
		self.threadList = wx.ListBox(self, style=wx.LB_SINGLE | wx.LB_NEEDED_SB)
		self.threadList.SetName("Codex threads")
		self.threadList.Bind(wx.EVT_LISTBOX, self._onThreadSelected)
		self.threadList.Bind(wx.EVT_LISTBOX_DCLICK, self._onOpenThread)
		self.threadList.Bind(wx.EVT_KEY_DOWN, self._onThreadKeyDown)

		leftSizer.Add(leftLabel, 0, wx.BOTTOM, 4)
		leftSizer.Add(self.projectList, 1, wx.EXPAND)
		rightSizer.Add(rightLabel, 0, wx.BOTTOM, 4)
		rightSizer.Add(self.threadList, 1, wx.EXPAND)

		contentSizer.Add(leftSizer, 1, wx.EXPAND | wx.RIGHT, 10)
		contentSizer.Add(rightSizer, 1, wx.EXPAND)

		self.status = wx.StaticText(self, label="")
		self.status.SetName("Project picker status")

		buttonSizer = wx.BoxSizer(wx.HORIZONTAL)
		self.openProjectButton = wx.Button(self, label="Open Project")
		self.openThreadButton = wx.Button(self, label="Open Thread")
		self.addProjectButton = wx.Button(self, label="Add Project")
		self.newChatButton = wx.Button(self, label="New Chat")
		self.closeButton = wx.Button(self, id=wx.ID_CANCEL, label="Close")
		self.openProjectButton.Bind(wx.EVT_BUTTON, self._onOpenProject)
		self.openThreadButton.Bind(wx.EVT_BUTTON, self._onOpenThread)
		self.addProjectButton.Bind(wx.EVT_BUTTON, self._onAddProject)
		self.newChatButton.Bind(wx.EVT_BUTTON, self._onNewChat)
		self.closeButton.Bind(wx.EVT_BUTTON, self._onClose)

		buttonSizer.Add(self.openProjectButton, 0, wx.RIGHT, 8)
		buttonSizer.Add(self.openThreadButton, 0, wx.RIGHT, 8)
		buttonSizer.Add(self.addProjectButton, 0, wx.RIGHT, 8)
		buttonSizer.Add(self.newChatButton, 0, wx.RIGHT, 8)
		buttonSizer.AddStretchSpacer(1)
		buttonSizer.Add(self.closeButton, 0)

		rootSizer.Add(contentSizer, 1, wx.EXPAND | wx.ALL, 10)
		rootSizer.Add(self.status, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
		rootSizer.Add(buttonSizer, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
		self.SetSizerAndFit(rootSizer)
		self.SetMinSize((760, 420))
		self.Bind(wx.EVT_CHAR_HOOK, self._onCharHook)
		self.Bind(wx.EVT_ACTIVATE, self._onActivate)
		wx.CallLater(0, self._setInitialFocus)
		wx.CallLater(250, self._setInitialFocus)
		wx.CallLater(750, self._setInitialFocus)

	def _setInitialFocus(self):
		try:
			if self.projectList.GetCount() > 0:
				self.projectList.SetSelection(0 if self.projectList.GetSelection() < 0 else self.projectList.GetSelection())
			self.SetFocus()
			self.projectList.SetFocus()
		except Exception:
			pass

	def _onActivate(self, evt):
		if evt.GetActive():
			try:
				self.Raise()
			except Exception:
				pass
			wx.CallLater(0, self._setInitialFocus)
		evt.Skip()

	def _refreshProjects(self, preferredPath=None):
		data = _loadCodexProjects()
		self._projects = data["projects"]
		self._selectedProjectPath = preferredPath or data["activeRoot"]
		projectLabels = []
		for project in self._projects:
			threadCount = len(project["threads"])
			label = "%s (%d thread%s)" % (
				project["name"],
				threadCount,
				"" if threadCount == 1 else "s",
			)
			projectLabels.append(label)
		self.projectList.SetItems(projectLabels)

		if not self._projects:
			self.threadList.SetItems([])
			self.status.SetLabel("No Codex projects found")
			self.openProjectButton.Enable(False)
			self.openThreadButton.Enable(False)
			self.newChatButton.Enable(False)
			return

		index = 0
		if self._selectedProjectPath:
			for i, project in enumerate(self._projects):
				if _normalizePath(project["path"]) == _normalizePath(self._selectedProjectPath):
					index = i
					break
		self.projectList.SetSelection(index)
		self._selectedProjectPath = self._projects[index]["path"]
		self._refreshThreads()
		self.openProjectButton.Enable(True)
		self.newChatButton.Enable(True)

	def _selectedProject(self):
		if self.projectList.GetSelection() < 0 or self.projectList.GetSelection() >= len(self._projects):
			return None
		return self._projects[self.projectList.GetSelection()]

	def _selectedThread(self):
		project = self._selectedProject()
		if project is None:
			return None
		threads = project["threads"]
		index = self.threadList.GetSelection()
		if index < 0 or index >= len(threads):
			return None
		return threads[index]

	def _refreshThreads(self):
		project = self._selectedProject()
		if project is None:
			self.threadList.SetItems([])
			self.status.SetLabel("No project selected")
			self.openThreadButton.Enable(False)
			return
		threads = project["threads"]
		if threads:
			self.threadList.SetItems([thread["title"] for thread in threads])
			self.threadList.SetSelection(0)
			self.status.SetLabel("%s has %d thread%s" % (project["name"], len(threads), "" if len(threads) == 1 else "s"))
			self.openThreadButton.Enable(True)
		else:
			self.threadList.SetItems(["No threads found"])
			self.threadList.SetSelection(0)
			self.status.SetLabel("%s has no threads yet" % project["name"])
			self.openThreadButton.Enable(False)

	def _onProjectSelected(self, evt):
		project = self._selectedProject()
		if project is not None:
			self._selectedProjectPath = project["path"]
		self._refreshThreads()
		evt.Skip()

	def _onThreadSelected(self, evt):
		thread = self._selectedThread()
		if thread is None:
			evt.Skip()
			return
		ui.message(thread["title"])
		evt.Skip()

	def _onProjectKeyDown(self, evt):
		keyCode = evt.GetKeyCode()
		if keyCode in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
			self._onOpenProject(None)
			return
		evt.Skip()

	def _onThreadKeyDown(self, evt):
		keyCode = evt.GetKeyCode()
		if keyCode in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
			self._onOpenThread(None)
			return
		evt.Skip()

	def _onCharHook(self, evt):
		keyCode = evt.GetKeyCode()
		if keyCode not in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
			evt.Skip()
			return
		try:
			focus = wx.Window.FindFocus()
		except Exception:
			focus = None
		if focus is self.threadList:
			self._onOpenThread(None)
			return
		if focus is self.projectList:
			self._onOpenProject(None)
			return
		evt.Skip()

	def _onOpenProject(self, evt):
		project = self._selectedProject()
		if project is None:
			ui.message("Choose a project first")
			return
		if not _setActiveProjectRoot(project["path"]):
			ui.message("Could not activate the selected project")
			return
		if not _launchCodexUrl("codex://new?path=%s" % quote(project["path"], safe="")):
			ui.message("Could not open the selected project")
			return
		ui.message("Opening %s" % project["name"])
		self.EndModal(wx.ID_OK)

	def _onOpenThread(self, evt):
		project = self._selectedProject()
		thread = self._selectedThread()
		if project is None:
			ui.message("Choose a project first")
			return
		if thread is None:
			ui.message("Choose a thread first")
			return
		if not _setActiveProjectRoot(project["path"]):
			ui.message("Could not activate the selected project")
			return
		if not _launchCodexUrl("codex://threads/%s" % quote(thread["id"], safe="")):
			ui.message("Could not open the selected thread")
			return
		ui.message("Opening %s" % thread["title"])
		self.EndModal(wx.ID_OK)

	def _onAddProject(self, evt):
		dlg = wx.DirDialog(self, message="Choose a Codex project folder")
		try:
			if dlg.ShowModal() != wx.ID_OK:
				return
			root = dlg.GetPath()
		finally:
			dlg.Destroy()
		if not root:
			return
		if not _setActiveProjectRoot(root):
			ui.message("Could not save the selected project")
			return
		self._refreshProjects(preferredPath=root)
		ui.message("%s added" % _projectDisplayName(root))

	def _onNewChat(self, evt):
		project = self._selectedProject()
		if project is None:
			ui.message("Choose a project first")
			return
		if not _setActiveProjectRoot(project["path"]):
			ui.message("Could not activate the selected project")
			return
		if not _launchCodexUrl("codex://new?path=%s" % quote(project["path"], safe="")):
			ui.message("Could not start a new chat in the selected project")
			return
		ui.message("Starting a new chat in %s" % project["name"])
		self.EndModal(wx.ID_OK)

	def _onClose(self, evt):
		self.EndModal(wx.ID_CANCEL)


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
	scriptCategory = "Codex Accessibility"

	__gestures = {
		"kb:NVDA+alt+c": "openCodexMenus",
		"kb:NVDA+alt+p": "openCodexProjectPicker",
		"kb:NVDA+alt+downArrow": "nextCodexMessage",
		"kb:NVDA+alt+upArrow": "previousCodexMessage",
		"kb:NVDA+alt+space": "currentCodexMessage",
		"kb:NVDA+alt+u": "reportCodexUsageLimits",
		"kb:NVDA+alt+d": "codexDebugInfo",
	}

	def __init__(self):
		super(GlobalPlugin, self).__init__()
		self._transcriptPath = None
		self._messages = []
		self._index = None

	def _refreshTranscript(self):
		path, messages = _loadTranscript()
		if not messages:
			self._transcriptPath = path
			self._messages = []
			self._index = None
			return False
		if path != self._transcriptPath or len(messages) != len(self._messages):
			self._transcriptPath = path
			self._messages = messages
			self._index = len(messages) - 1
		else:
			self._messages = messages
		return True

	def _requireCodex(self):
		if _isCodexForeground():
			return True
		ui.message("Codex is not focused")
		return False

	def script_openCodexMenus(self, gesture):
		"""Open an accessible mirror of the Codex menus."""
		if not self._requireCodex():
			return
		if gui is None or getattr(gui, "mainFrame", None) is None:
			ui.message("Codex menus are unavailable because NVDA's user interface is not ready")
			return
		windowHandle = _topLevelWindowHandle()
		wx.CallAfter(self._showMenu, windowHandle)

	def script_openCodexProjectPicker(self, gesture):
		"""Open an accessible mirror of Codex projects and threads."""
		if gui is None or getattr(gui, "mainFrame", None) is None:
			ui.message("Codex projects are unavailable because NVDA's user interface is not ready")
			return
		windowHandle = _topLevelWindowHandle()
		try:
			codexPath = api.getForegroundObject().appModule.appPath
		except Exception:
			codexPath = None
		wx.CallAfter(self._showProjectPicker, windowHandle, codexPath)

	def _showMenu(self, windowHandle):
		menu = wx.Menu()
		handlers = []
		for sectionName, items in MENU_SECTIONS:
			submenu = wx.Menu()
			for itemName, gestureName in items:
				item = submenu.Append(wx.ID_ANY, itemName)
				if gestureName is None:
					item.Enable(False)
				else:
					handler = self._menuHandler(windowHandle, gestureName, itemName)
					gui.mainFrame.Bind(wx.EVT_MENU, handler, item)
					handlers.append((item, handler))
			menu.AppendSubMenu(submenu, sectionName)
		try:
			gui.mainFrame.PopupMenu(menu)
		finally:
			for item, handler in handlers:
				try:
					gui.mainFrame.Unbind(wx.EVT_MENU, id=item.GetId(), handler=handler)
				except Exception:
					pass
			menu.Destroy()

	def _showProjectPicker(self, windowHandle, codexPath=None):
		dlg = _ProjectThreadDialog(gui.mainFrame, windowHandle, codexPath=codexPath)
		try:
			dlg.ShowModal()
		finally:
			dlg.Destroy()

	def _menuHandler(self, windowHandle, gestureName, itemName):
		def handler(evt):
			_restoreCodexFocus(windowHandle)
			wx.CallLater(120, _sendGesture, gestureName, itemName)

		return handler

	def script_nextCodexMessage(self, gesture):
		"""Move to the next Codex transcript message."""
		self._moveTranscript(1)

	def script_previousCodexMessage(self, gesture):
		"""Move to the previous Codex transcript message."""
		self._moveTranscript(-1)

	def script_currentCodexMessage(self, gesture):
		"""Read the current Codex transcript message."""
		if not self._requireCodex():
			return
		if not self._refreshTranscript():
			ui.message("No Codex transcript messages found")
			return
		if self._index is None:
			self._index = len(self._messages) - 1
		ui.message(_summarize(self._messages[self._index]))

	def script_codexDebugInfo(self, gesture):
		"""Report Codex transcript debug information."""
		if not self._requireCodex():
			return
		path, messages = _loadTranscript()
		if not messages:
			ui.message("No Codex transcript messages found")
			return
		ui.message("Transcript has %d messages. Latest: %s" % (len(messages), _summarize(messages[-1], limit=500)))

	def script_reportCodexUsageLimits(self, gesture):
		"""Report current Codex account usage limits."""
		try:
			ui.message(_readUsageSummary())
		except RuntimeError as e:
			ui.message(str(e))

	def _moveTranscript(self, offset):
		if not self._requireCodex():
			return
		if not self._refreshTranscript():
			ui.message("No Codex transcript messages found")
			return
		if self._index is None:
			self._index = 0 if offset > 0 else len(self._messages) - 1
		else:
			self._index = max(0, min(len(self._messages) - 1, self._index + offset))
		ui.message(_summarize(self._messages[self._index]))
