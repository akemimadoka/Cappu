"use strict";

const vscode = require("vscode");
const {
  CappuLspClient,
  defaultPythonCommand,
  resolveServerScript,
} = require("./lsp_client");

let activeClient = null;
let startingClient = null;
let lifecycleGen = 0;
let diagnosticsCollection = null;
let outputChannel = null;

function toVsCodeRange(range) {
  const start = range && range.start ? range.start : { line: 0, character: 0 };
  const end = range && range.end ? range.end : start;
  return new vscode.Range(
    new vscode.Position(Math.max(0, start.line || 0), Math.max(0, start.character || 0)),
    new vscode.Position(Math.max(0, end.line || 0), Math.max(0, end.character || 0))
  );
}

function toVsCodeSeverity(severity) {
  switch (severity) {
    case 1:
      return vscode.DiagnosticSeverity.Error;
    case 2:
      return vscode.DiagnosticSeverity.Warning;
    case 3:
      return vscode.DiagnosticSeverity.Information;
    case 4:
      return vscode.DiagnosticSeverity.Hint;
    default:
      return vscode.DiagnosticSeverity.Error;
  }
}

function toVsCodeSymbolKind(kind) {
  const map = {
    5: vscode.SymbolKind.Class,
    10: vscode.SymbolKind.Enum,
    11: vscode.SymbolKind.Interface,
    12: vscode.SymbolKind.Function,
    23: vscode.SymbolKind.Struct,
  };
  return map[kind] !== undefined ? map[kind] : vscode.SymbolKind.Function;
}

function toVsCodeDocumentSymbol(sym) {
  const range = toVsCodeRange(sym.range);
  const selRange = sym.selectionRange ? toVsCodeRange(sym.selectionRange) : range;
  const docSym = new vscode.DocumentSymbol(
    sym.name || "<anonymous>",
    sym.detail || "",
    toVsCodeSymbolKind(sym.kind),
    range,
    selRange
  );
  if (Array.isArray(sym.children) && sym.children.length > 0) {
    docSym.children = sym.children.map(toVsCodeDocumentSymbol);
  }
  return docSym;
}

function isCappuDocument(doc) {
  return Boolean(doc && doc.languageId === "cappu" && doc.uri && doc.uri.scheme === "file");
}

function applyDiagnostics(uriString, lspDiagnostics, version) {
  if (!diagnosticsCollection) {
    return;
  }
  const uri = vscode.Uri.parse(uriString);
  const openDoc = vscode.workspace.textDocuments.find((d) => d.uri.toString() === uriString);
  if (openDoc && typeof version === "number" && openDoc.version !== version) {
    return;
  }
  const converted = lspDiagnostics.map((item) => {
    const diag = new vscode.Diagnostic(
      toVsCodeRange(item.range),
      item.message || "Cappu diagnostic",
      toVsCodeSeverity(item.severity)
    );
    if (item.code !== undefined && item.code !== null) {
      diag.code = item.code;
    }
    diag.source = item.source || "cappu";
    return diag;
  });
  diagnosticsCollection.set(uri, converted);
}

async function stopTrackedClients() {
  const myGen = ++lifecycleGen;
  const toStop = [];
  if (startingClient) {
    toStop.push(startingClient);
    startingClient = null;
  }
  if (activeClient) {
    if (!toStop.includes(activeClient)) {
      toStop.push(activeClient);
    }
    activeClient = null;
  }
  await Promise.all(
    toStop.map((client) => Promise.resolve().then(() => client.stop()).catch(() => {}))
  );
  return myGen;
}

async function startClient(context, expectedGen) {
  const myGen = expectedGen !== undefined ? expectedGen : ++lifecycleGen;
  const cfg = vscode.workspace.getConfiguration("cappu.lsp");
  if (!cfg.get("enabled", true)) {
    outputChannel.appendLine("Cappu LSP is disabled by configuration (cappu.lsp.enabled = false).");
    return;
  }
  const pythonPath = (cfg.get("pythonPath", "") || "").trim() || defaultPythonCommand();
  const serverPath = resolveServerScript(context.extensionPath, cfg.get("serverPath", ""));
  const cappuPath = (cfg.get("cappuPath", "") || "").trim();
  const workspaceFolder =
    vscode.workspace.workspaceFolders && vscode.workspace.workspaceFolders.length > 0
      ? vscode.workspace.workspaceFolders[0]
      : null;

  const client = new CappuLspClient({
    pythonPath,
    serverPath,
    cappuPath,
    cwd: workspaceFolder ? workspaceFolder.uri.fsPath : undefined,
    onDiagnostics: (uri, diagnostics, version) => {
      if (myGen !== lifecycleGen || activeClient !== client) {
        return;
      }
      applyDiagnostics(uri, diagnostics, version);
    },
    onMessage: (type, message) => {
      if (myGen !== lifecycleGen || (activeClient !== client && startingClient !== client)) {
        return;
      }
      outputChannel.appendLine(`[server:${type}] ${message}`);
      if (type === 1) {
        vscode.window.showErrorMessage(`Cappu LSP: ${message}`);
      } else if (type === 2) {
        vscode.window.showWarningMessage(`Cappu LSP: ${message}`);
      }
    },
    onLog: (message) => {
      if (myGen !== lifecycleGen) {
        return;
      }
      outputChannel.appendLine(message);
    },
    onExit: (code, signal) => {
      if (activeClient === client) {
        activeClient = null;
      }
      if (startingClient === client) {
        startingClient = null;
      }
      if (myGen !== lifecycleGen) {
        return;
      }
      outputChannel.appendLine(`Cappu LSP exited unexpectedly (code=${code}, signal=${signal}).`);
    },
  });

  startingClient = client;
  try {
    await client.start(workspaceFolder ? workspaceFolder.uri.toString() : null);
    if (startingClient === client) {
      startingClient = null;
    }
    if (myGen !== lifecycleGen) {
      await Promise.resolve().then(() => client.stop()).catch(() => {});
      return;
    }
    activeClient = client;
    outputChannel.appendLine(`Started Cappu LSP (${pythonPath} ${serverPath}).`);
    for (const doc of vscode.workspace.textDocuments) {
      if (isCappuDocument(doc)) {
        client.didOpen(doc.uri.toString(), doc.version, doc.getText());
      }
    }
  } catch (err) {
    if (startingClient === client) {
      startingClient = null;
    }
    if (myGen !== lifecycleGen) {
      await Promise.resolve().then(() => client.stop()).catch(() => {});
      return;
    }
    outputChannel.appendLine(`Could not start Cappu LSP: ${err.message}`);
    vscode.window.showWarningMessage(
      `Cappu LSP failed to start: ${err.message}. Check cappu.lsp.pythonPath / cappu.lsp.serverPath.`
    );
  }
}

async function restartClient(context) {
  const myGen = await stopTrackedClients();
  if (myGen !== lifecycleGen) {
    return;
  }
  if (diagnosticsCollection) {
    diagnosticsCollection.clear();
  }
  await startClient(context, myGen);
}

function activate(context) {
  outputChannel = vscode.window.createOutputChannel("Cappu Language Server");
  diagnosticsCollection = vscode.languages.createDiagnosticCollection("cappu");
  context.subscriptions.push(outputChannel, diagnosticsCollection);

  context.subscriptions.push(
    vscode.workspace.onDidOpenTextDocument((doc) => {
      if (activeClient && isCappuDocument(doc)) {
        activeClient.didOpen(doc.uri.toString(), doc.version, doc.getText());
      }
    }),
    vscode.workspace.onDidChangeTextDocument((event) => {
      if (activeClient && isCappuDocument(event.document)) {
        activeClient.didChange(
          event.document.uri.toString(),
          event.document.version,
          event.document.getText()
        );
      }
    }),
    vscode.workspace.onDidSaveTextDocument((doc) => {
      if (activeClient && isCappuDocument(doc)) {
        activeClient.didSave(doc.uri.toString(), doc.getText());
      }
    }),
    vscode.workspace.onDidCloseTextDocument((doc) => {
      if (activeClient && isCappuDocument(doc)) {
        activeClient.didClose(doc.uri.toString());
        diagnosticsCollection.delete(doc.uri);
      }
    }),
    vscode.languages.registerDocumentSymbolProvider(
      { language: "cappu", scheme: "file" },
      {
        async provideDocumentSymbols(doc) {
          if (!activeClient) {
            return [];
          }
          try {
            const symbols = await activeClient.documentSymbols(doc.uri.toString());
            return symbols.map(toVsCodeDocumentSymbol);
          } catch (err) {
            outputChannel.appendLine(`documentSymbol error: ${err.message}`);
            return [];
          }
        },
      }
    ),
    vscode.commands.registerCommand("cappu.restartServer", () => restartClient(context)),
    vscode.workspace.onDidChangeConfiguration((event) => {
      if (event.affectsConfiguration("cappu.lsp")) {
        restartClient(context);
      }
    })
  );

  startClient(context);
}

async function deactivate() {
  await stopTrackedClients();
}

module.exports = {
  activate,
  deactivate,
};
