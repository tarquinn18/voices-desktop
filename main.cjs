const { app, BrowserWindow, globalShortcut, Menu, session } = require('electron');
const path = require('node:path');
const origin = 'https://magicplace.ipv64.net';
const smoke = process.argv.includes('--smoke-test');
let window;
const trusted = (url) => { try { return new URL(url).origin === origin; } catch { return false; } };

if (!app.requestSingleInstanceLock()) app.quit();
else {
  app.on('second-instance', () => { if (window) { window.restore(); window.focus(); } });
  app.whenReady().then(async () => {
    session.defaultSession.setPermissionRequestHandler((contents, permission, callback, details) => {
      callback(['media', 'fullscreen'].includes(permission) && trusted(details.requestingUrl || contents?.getURL()));
    });
    session.defaultSession.setPermissionCheckHandler((_contents, permission, requestingOrigin) => (
      ['media', 'fullscreen'].includes(permission) && trusted(requestingOrigin)
    ));
    window = new BrowserWindow({ width: 1280, height: 800, minWidth: 700, minHeight: 500, show: !smoke,
      title: 'Voices', backgroundColor: '#0c0d14',
      webPreferences: { preload: path.join(__dirname, 'preload.cjs'), contextIsolation: true, sandbox: true,
        nodeIntegration: false, webSecurity: true, backgroundThrottling: false },
    });
    window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
    window.webContents.on('will-navigate', (event, url) => { if (!trusted(url)) event.preventDefault(); });
    window.webContents.on('will-redirect', (event, url) => { if (!trusted(url)) event.preventDefault(); });
    const toggleMic = () => { if (window && !window.isDestroyed()) window.webContents.send('voices:toggle-microphone'); };
    Menu.setApplicationMenu(Menu.buildFromTemplate([
      { label: 'Voices', submenu: [{ label: 'Переключить микрофон', accelerator: 'CommandOrControl+Shift+M', click: toggleMic }, { type: 'separator' }, { role: 'quit', label: 'Закрыть приложение' }] },
      { label: 'Правка', submenu: [{ role: 'undo', label: 'Отменить' }, { role: 'redo', label: 'Повторить' }, { type: 'separator' }, { role: 'cut', label: 'Вырезать' }, { role: 'copy', label: 'Копировать' }, { role: 'paste', label: 'Вставить' }, { role: 'selectAll', label: 'Выделить всё' }] },
      { label: 'Вид', submenu: [{ role: 'reload', label: 'Обновить' }, { role: 'togglefullscreen', label: 'На весь экран' }] },
    ]));
    // A global toggle is the first native integration. Hold-to-talk requires a
    // separate key-down/key-up hook and is deliberately not simulated here.
    if (!smoke && !globalShortcut.register('CommandOrControl+Shift+M', toggleMic)) console.warn('Global microphone shortcut is already taken');
    window.webContents.on('did-fail-load', (_event, code, message, url, mainFrame) => {
      if (mainFrame) { console.error(`Voices load failed: ${code} ${message}`); if (smoke) app.exit(1); }
    });
    await window.loadURL(`${origin}/call/`);
    if (smoke) { console.log('Voices desktop page loaded'); app.exit(0); }
  }).catch(error => { console.error(error); app.exit(1); });
  app.on('will-quit', () => globalShortcut.unregisterAll());
  app.on('window-all-closed', () => app.quit());
}
