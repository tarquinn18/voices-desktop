const { contextBridge, ipcRenderer } = require('electron');
contextBridge.exposeInMainWorld('voicesDesktop', Object.freeze({
  onToggleMicrophone(callback) {
    const listener = () => callback();
    ipcRenderer.on('voices:toggle-microphone', listener);
    return () => ipcRenderer.removeListener('voices:toggle-microphone', listener);
  },
}));
