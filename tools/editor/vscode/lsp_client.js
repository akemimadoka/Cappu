"use strict";

const { spawn } = require("child_process");
const fs = require("fs");
const path = require("path");

/**
 * Encode a JSON-RPC 2.0 object with LSP Content-Length header (UTF-8 byte length).
 */
function encodeMessage(payload) {
  const body = Buffer.from(JSON.stringify(payload), "utf8");
  const header = Buffer.from(`Content-Length: ${body.length}\r\n\r\n`, "ascii");
  return Buffer.concat([header, body]);
}

/**
 * Incremental LSP Content-Length byte-stream framer.
 */
class JsonRpcFramer {
  constructor(onMessage, onError) {
    this._buffer = Buffer.alloc(0);
    this._onMessage = onMessage;
    this._onError = onError || (() => {});
  }

  push(chunk) {
    if (!chunk || chunk.length === 0) {
      return;
    }
    this._buffer = Buffer.concat([this._buffer, Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk)]);
    while (true) {
      let sepIndex = this._buffer.indexOf("\r\n\r\n");
      let sepLen = 4;
      const lfIndex = this._buffer.indexOf("\n\n");
      if (lfIndex !== -1 && (sepIndex === -1 || lfIndex < sepIndex)) {
        sepIndex = lfIndex;
        sepLen = 2;
      }
      if (sepIndex === -1) {
        return;
      }
      const headerText = this._buffer.slice(0, sepIndex).toString("ascii");
      let contentLength = null;
      for (const line of headerText.split(/\r?\n/)) {
        const colon = line.indexOf(":");
        if (colon === -1) {
          continue;
        }
        const key = line.slice(0, colon).trim().toLowerCase();
        if (key === "content-length") {
          const parsed = Number.parseInt(line.slice(colon + 1).trim(), 10);
          if (Number.isFinite(parsed) && parsed >= 0) {
            contentLength = parsed;
          }
        }
      }
      const bodyStart = sepIndex + sepLen;
      if (contentLength === null) {
        this._buffer = this._buffer.slice(bodyStart);
        this._onError(new Error(`Missing or invalid Content-Length header: ${headerText}`));
        continue;
      }
      if (this._buffer.length < bodyStart + contentLength) {
        return;
      }
      const bodyBytes = this._buffer.slice(bodyStart, bodyStart + contentLength);
      this._buffer = this._buffer.slice(bodyStart + contentLength);
      try {
        const msg = JSON.parse(bodyBytes.toString("utf8"));
        this._onMessage(msg);
      } catch (err) {
        this._onError(err);
      }
    }
  }
}

/**
 * Resolve the path to tools/lsp/cappu_lsp.py from explicit config or extension path.
 */
function resolveServerScript(extensionPath, configuredPath) {
  if (configuredPath && typeof configuredPath === "string" && configuredPath.trim()) {
    return path.resolve(configuredPath.trim());
  }
  const candidate = path.resolve(extensionPath, "..", "..", "lsp", "cappu_lsp.py");
  if (fs.existsSync(candidate)) {
    return candidate;
  }
  return candidate;
}

/**
 * Default Python executable name for the current platform.
 */
function defaultPythonCommand() {
  return process.platform === "win32" ? "python" : "python3";
}

/**
 * Zero-dependency stdio JSON-RPC client for tools/lsp/cappu_lsp.py.
 */
class CappuLspClient {
  constructor(options) {
    this.pythonPath = (options && options.pythonPath) || defaultPythonCommand();
    this.serverPath = options && options.serverPath;
    this.cappuPath = (options && options.cappuPath) || "";
    this.cwd = (options && options.cwd) || undefined;
    this.requestTimeoutMs = (options && options.requestTimeoutMs) || 15000;
    this.onDiagnostics = (options && options.onDiagnostics) || (() => {});
    this.onMessage = (options && options.onMessage) || (() => {});
    this.onLog = (options && options.onLog) || (() => {});
    this.onExit = (options && options.onExit) || (() => {});

    this._proc = null;
    this._nextId = 1;
    this._pending = new Map();
    this._initialized = false;
    this._stopping = false;
    this._framer = new JsonRpcFramer(
      (msg) => this._handleIncoming(msg),
      (err) => this.onLog(`LSP framing error: ${err.message}`)
    );
  }

  get isRunning() {
    return Boolean(this._proc && this._proc.exitCode === null && !this._proc.killed);
  }

  async start(rootUri) {
    if (this.isRunning) {
      return;
    }
    if (!this.serverPath || !fs.existsSync(this.serverPath)) {
      throw new Error(`Cappu LSP server script not found: ${this.serverPath}`);
    }
    this._stopping = false;
    this._initialized = false;
    const args = ["-u", this.serverPath];
    if (this.cappuPath && this.cappuPath.trim()) {
      args.push("--cappu", this.cappuPath.trim());
    }
    const child = spawn(this.pythonPath, args, {
      cwd: this.cwd,
      stdio: ["pipe", "pipe", "pipe"],
    });
    this._proc = child;

    child.stdout.on("data", (chunk) => this._framer.push(chunk));
    child.stderr.on("data", (chunk) => {
      const text = chunk.toString("utf8").trim();
      if (text) {
        this.onLog(`[stderr] ${text}`);
      }
    });
    child.on("error", (err) => {
      this._rejectAllPending(err);
      this.onLog(`Failed to spawn Cappu LSP: ${err.message}`);
    });
    child.on("exit", (code, signal) => {
      this._initialized = false;
      this._proc = null;
      this._rejectAllPending(new Error(`Cappu LSP exited (code=${code}, signal=${signal})`));
      if (!this._stopping) {
        this.onExit(code, signal);
      }
    });

    const initResult = await this.sendRequest("initialize", {
      processId: process.pid,
      rootUri: rootUri || null,
      capabilities: {
        general: { positionEncodings: ["utf-16"] },
        textDocument: {
          synchronization: { didSave: true },
          publishDiagnostics: {},
          documentSymbol: { hierarchicalDocumentSymbolSupport: true },
        },
      },
    });
    this._initialized = true;
    this.sendNotification("initialized", {});
    return initResult;
  }

  sendRequest(method, params) {
    if (!this.isRunning || !this._proc.stdin.writable) {
      return Promise.reject(new Error("Cappu LSP process is not running"));
    }
    const id = this._nextId++;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        if (this._pending.has(id)) {
          this._pending.delete(id);
          reject(new Error(`LSP request '${method}' timed out after ${this.requestTimeoutMs}ms`));
        }
      }, this.requestTimeoutMs);
      this._pending.set(id, { resolve, reject, timer });
      try {
        this._proc.stdin.write(encodeMessage({ jsonrpc: "2.0", id, method, params }));
      } catch (err) {
        clearTimeout(timer);
        this._pending.delete(id);
        reject(err);
      }
    });
  }

  sendNotification(method, params) {
    if (!this.isRunning || !this._proc.stdin.writable) {
      return false;
    }
    try {
      this._proc.stdin.write(encodeMessage({ jsonrpc: "2.0", method, params }));
      return true;
    } catch (err) {
      this.onLog(`Failed to send notification '${method}': ${err.message}`);
      return false;
    }
  }

  didOpen(uri, version, text) {
    if (!this._initialized) {
      return false;
    }
    return this.sendNotification("textDocument/didOpen", {
      textDocument: { uri, languageId: "cappu", version, text },
    });
  }

  didChange(uri, version, text) {
    if (!this._initialized) {
      return false;
    }
    return this.sendNotification("textDocument/didChange", {
      textDocument: { uri, version },
      contentChanges: [{ text }],
    });
  }

  didSave(uri, text) {
    if (!this._initialized) {
      return false;
    }
    const params = { textDocument: { uri } };
    if (typeof text === "string") {
      params.text = text;
    }
    return this.sendNotification("textDocument/didSave", params);
  }

  didClose(uri) {
    if (!this._initialized) {
      return false;
    }
    return this.sendNotification("textDocument/didClose", {
      textDocument: { uri },
    });
  }

  async documentSymbols(uri) {
    if (!this._initialized) {
      return [];
    }
    const result = await this.sendRequest("textDocument/documentSymbol", {
      textDocument: { uri },
    });
    return Array.isArray(result) ? result : [];
  }

  async definition(uri, line, character) {
    if (!this._initialized) {
      return null;
    }
    return this.sendRequest("textDocument/definition", {
      textDocument: { uri },
      position: { line, character },
    });
  }

  async hover(uri, line, character) {
    if (!this._initialized) {
      return null;
    }
    return this.sendRequest("textDocument/hover", {
      textDocument: { uri },
      position: { line, character },
    });
  }

  async completion(uri, line, character, triggerCharacter) {
    if (!this._initialized) {
      return [];
    }
    const params = {
      textDocument: { uri },
      position: { line, character },
    };
    if (triggerCharacter) {
      params.context = { triggerKind: 2, triggerCharacter };
    }
    const result = await this.sendRequest("textDocument/completion", params);
    if (Array.isArray(result)) {
      return result;
    }
    if (result && Array.isArray(result.items)) {
      return result.items;
    }
    return [];
  }

  async references(uri, line, character, includeDeclaration = true) {
    if (!this._initialized) {
      return [];
    }
    const result = await this.sendRequest("textDocument/references", {
      textDocument: { uri },
      position: { line, character },
      context: { includeDeclaration: Boolean(includeDeclaration) },
    });
    return Array.isArray(result) ? result : [];
  }

  async workspaceSymbols(query) {
    if (!this._initialized) {
      return [];
    }
    const result = await this.sendRequest("workspace/symbol", {
      query: typeof query === "string" ? query : "",
    });
    return Array.isArray(result) ? result : [];
  }

  async signatureHelp(uri, line, character, triggerCharacter) {
    if (!this._initialized) {
      return null;
    }
    const params = {
      textDocument: { uri },
      position: { line, character },
    };
    if (triggerCharacter) {
      params.context = { triggerKind: 2, triggerCharacter, isRetrigger: false };
    }
    return this.sendRequest("textDocument/signatureHelp", params);
  }

  async prepareRename(uri, line, character) {
    if (!this._initialized) {
      return null;
    }
    return this.sendRequest("textDocument/prepareRename", {
      textDocument: { uri },
      position: { line, character },
    });
  }

  async rename(uri, line, character, newName) {
    if (!this._initialized) {
      return null;
    }
    return this.sendRequest("textDocument/rename", {
      textDocument: { uri },
      position: { line, character },
      newName: String(newName),
    });
  }

  async stop() {
    this._stopping = true;
    const proc = this._proc;
    if (!proc) {
      return;
    }
    try {
      if (this._initialized && this.isRunning) {
        await Promise.race([
          this.sendRequest("shutdown", null).catch(() => {}),
          new Promise((resolve) => setTimeout(resolve, 2000)),
        ]);
        this.sendNotification("exit", null);
      }
    } finally {
      this._initialized = false;
      this._rejectAllPending(new Error("Cappu LSP client stopped"));
      await new Promise((resolve) => {
        if (proc.exitCode !== null || proc.killed) {
          resolve();
          return;
        }
        const killTimer = setTimeout(() => {
          try {
            proc.kill();
          } catch (_) {
            // ignore
          }
          resolve();
        }, 1000);
        proc.once("exit", () => {
          clearTimeout(killTimer);
          resolve();
        });
      });
      this._proc = null;
    }
  }

  _handleIncoming(msg) {
    if (!msg || typeof msg !== "object") {
      return;
    }
    if (Object.prototype.hasOwnProperty.call(msg, "id") && !msg.method) {
      const pending = this._pending.get(msg.id);
      if (!pending) {
        return;
      }
      clearTimeout(pending.timer);
      this._pending.delete(msg.id);
      if (msg.error) {
        pending.reject(new Error(`LSP error ${msg.error.code}: ${msg.error.message}`));
      } else {
        pending.resolve(msg.result);
      }
      return;
    }
    if (msg.method === "textDocument/publishDiagnostics" && msg.params) {
      const { uri, diagnostics, version } = msg.params;
      if (typeof uri === "string" && Array.isArray(diagnostics)) {
        this.onDiagnostics(uri, diagnostics, version);
      }
      return;
    }
    if (msg.method === "window/showMessage" && msg.params) {
      this.onMessage(msg.params.type, msg.params.message);
      return;
    }
    if (msg.method === "window/logMessage" && msg.params) {
      this.onLog(msg.params.message);
    }
  }

  _rejectAllPending(err) {
    for (const [, pending] of this._pending) {
      clearTimeout(pending.timer);
      pending.reject(err);
    }
    this._pending.clear();
  }
}

module.exports = {
  CappuLspClient,
  JsonRpcFramer,
  defaultPythonCommand,
  encodeMessage,
  resolveServerScript,
};
