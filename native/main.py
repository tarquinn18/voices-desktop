import asyncio
import json
import queue
import threading
import tkinter as tk
from tkinter import ttk
from urllib.request import Request, urlopen

import numpy as np
import sounddevice as sd
from livekit import rtc

from audio import BLOCK, RATE, NOISE_MODES, create_filter, mix_tracks, track_buffer

ORIGIN = 'https://magicplace.ipv64.net'
ROOMS = ('Магическое место', 'Гостиница «У Рина с Ралом»', 'Подземелье урона кринжом',
         'Палатка на Сигиле', 'Комната отдыха в ярости', 'Зеленая дверь в белой стене',
         'Под дубом', 'Логово Не-Баала')
OFF = 'Выкл.'


def api(path, body=None, token=None):
    headers = {'Content-Type': 'application/json'}
    if token:
        headers['Authorization'] = f'Bearer {token}'
    request = Request(ORIGIN + path, json.dumps(body).encode() if body is not None else None, headers)
    with urlopen(request, timeout=5) as response:
        return json.load(response)


async def listen(room_id, name, commands, events, stop):
    room = rtc.Room()
    tracks = {}
    readers = {}
    music_owners = None
    output_frames = queue.Queue(maxsize=3)
    disconnected = False
    output = None

    async def read_track(track, frames):
        stream = rtc.AudioStream(track, sample_rate=RATE, num_channels=2, frame_size_ms=20, capacity=6)
        try:
            async for event in stream:
                pcm = np.frombuffer(event.frame.data, dtype=np.int16)
                if pcm.size == BLOCK * 2:
                    frames.append(pcm.astype(np.float32).reshape(BLOCK, 2) / 32768)
        finally:
            await stream.aclose()

    @room.on('track_subscribed')
    def subscribed(track, publication, participant):
        if track.kind != rtc.TrackKind.KIND_AUDIO or track.sid in readers:
            return
        frames = track_buffer()
        microphone = publication.source == rtc.TrackSource.SOURCE_MICROPHONE
        tracks[track.sid] = (participant.identity, microphone, frames)
        readers[track.sid] = asyncio.create_task(read_track(track, frames))

    @room.on('track_unsubscribed')
    def unsubscribed(track, _publication, _participant):
        tracks.pop(track.sid, None)
        task = readers.pop(track.sid, None)
        if task:
            task.cancel()

    @room.on('disconnected')
    def on_disconnect(*_args):
        nonlocal disconnected
        disconnected = True

    async def refresh_music(token):
        nonlocal music_owners
        known_owner = None
        while not stop.is_set() and not disconnected:
            try:
                status = await asyncio.to_thread(api, f'/api/music-mode/status?roomId={room_id}', None, token)
                if status.get('active'):
                    identity = status.get('ownerIdentity')
                    peers = list(room.remote_participants.values())
                    matches = {p.identity for p in peers if p.name == status.get('ownerName')}
                    if identity:
                        matches = {identity}
                    elif known_owner in room.remote_participants:
                        matches.add(known_owner)
                    known_owner = next(iter(matches)) if len(matches) == 1 else None
                    music_owners = matches or None
                else:
                    music_owners, known_owner = set(), None
            except Exception:
                music_owners = None
            await asyncio.sleep(2)

    def playback(out, frame_count, _time, _status):
        try:
            out[:] = output_frames.get_nowait() if frame_count == BLOCK else 0
        except queue.Empty:
            out.fill(0)

    status_task = None
    try:
        details = await asyncio.to_thread(api, '/api/connection-details', {'roomId': room_id, 'name': name})
        if stop.is_set():
            return
        await asyncio.wait_for(room.connect(details['serverUrl'], details['token']), timeout=15)
        if stop.is_set():
            return
        status_task = asyncio.create_task(refresh_music(details['appToken']))
        output = sd.OutputStream(samplerate=RATE, channels=2, dtype='float32', blocksize=BLOCK, callback=playback)
        output.start()
        events.put(('status', 'Подключено · прослушивание'))
        mode = OFF
        voice_filter = None
        initialization = None
        desired = OFF
        loop = asyncio.get_running_loop()
        deadline = loop.time()
        while not stop.is_set() and not disconnected:
            while not commands.empty():
                desired = commands.get_nowait()
            if initialization and initialization[1].done():
                requested, task = initialization
                initialization = None
                if requested == desired:
                    try:
                        voice_filter = task.result()
                        mode = desired
                        events.put(('status', f'Подключено · {mode}'))
                    except Exception as error:
                        mode = desired = OFF
                        voice_filter = None
                        events.put(('filter_error', f'Фильтр отключён: {error}'))
                else:
                    task.exception()
            if desired == OFF and mode != OFF:
                mode, voice_filter = OFF, None
                events.put(('status', 'Подключено · без фильтра'))
            elif desired != OFF and desired != mode and initialization is None:
                initialization = (desired, asyncio.create_task(asyncio.to_thread(create_filter, desired)))
                events.put(('status', f'Загрузка {desired}…'))
            block, filter_error = mix_tracks(tracks.values(), voice_filter, music_owners)
            if filter_error:
                voice_filter = None
                mode = desired = OFF
                events.put(('filter_error', f'Фильтр отключён: {filter_error}'))
            try:
                output_frames.put_nowait(block)
            except queue.Full:
                pass
            deadline = max(deadline + BLOCK / RATE, loop.time())
            await asyncio.sleep(max(0, deadline - loop.time()))
        if initialization:
            await asyncio.gather(initialization[1], return_exceptions=True)
    finally:
        if output:
            output.close()
        if status_task:
            status_task.cancel()
            await asyncio.gather(status_task, return_exceptions=True)
        tasks = list(readers.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await room.disconnect()


def main():
    window = tk.Tk()
    window.title('Voices — прослушивание')
    window.geometry('520x295')
    window.minsize(460, 270)
    panel = ttk.Frame(window, padding=22)
    panel.pack(fill='both', expand=True)
    name = tk.StringVar(value='')
    room_name = tk.StringVar(value=ROOMS[0])
    mode = tk.StringVar(value=OFF)
    status = tk.StringVar(value='Выберите комнату для прослушивания')
    events = queue.Queue()
    commands = queue.Queue()
    stop = threading.Event()
    worker = None
    closing = False

    def row(label, control):
        ttk.Label(panel, text=label).pack(anchor='w')
        control.pack(fill='x', pady=(3, 10))

    row('Имя', ttk.Entry(panel, textvariable=name))
    picker = ttk.Combobox(panel, textvariable=room_name, values=ROOMS[:6], state='readonly')
    row('Комната', picker)

    def poll_rooms():
        def fetch():
            try:
                counts = api('/api/rooms')['counts']
                available = tuple(title for i, title in enumerate(ROOMS, 1)
                                  if i <= 6 or counts.get(f'room-{i}', 2) < 2)
            except (OSError, ValueError, KeyError, TypeError):
                available = ROOMS[:6]
            events.put(('rooms', available))
        if not closing and not (worker and worker.is_alive()):
            threading.Thread(target=fetch, daemon=True).start()
        if not closing:
            window.after(5000, poll_rooms)
    filters = ttk.Combobox(panel, textvariable=mode, values=(OFF, *NOISE_MODES), state='readonly')
    row('Шумодав собеседников', filters)
    filters.bind('<<ComboboxSelected>>', lambda _event: commands.put(mode.get()))

    def join_or_leave():
        nonlocal worker, commands
        if worker and worker.is_alive():
            stop.set()
            action.state(['disabled'])
            return
        display_name = name.get().strip()
        if room_name.get() not in ROOMS:
            status.set('Выберите доступную комнату')
            return
        if not 2 <= len(display_name) <= 32:
            status.set('Имя должно содержать от 2 до 32 символов')
            return
        room_id = f'room-{ROOMS.index(room_name.get()) + 1}'
        commands = queue.Queue()
        commands.put(mode.get())
        stop.clear()

        def run():
            try:
                asyncio.run(listen(room_id, display_name, commands, events, stop))
            except Exception as error:
                events.put(('status', f'Подключение завершилось: {error}'))
            else:
                events.put(('status', 'Отключено'))
            finally:
                events.put(('done', ''))

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        picker.state(['disabled'])
        action.configure(text='Отключиться')
        status.set('Подключение…')

    action = ttk.Button(panel, text='Подключиться', command=join_or_leave)
    action.pack(anchor='w')
    ttk.Label(panel, textvariable=status, wraplength=460).pack(anchor='w', pady=(10, 0))

    def refresh():
        while not events.empty():
            event, value = events.get_nowait()
            if event == 'rooms':
                if not (worker and worker.is_alive()):
                    picker.configure(values=value)
                    if room_name.get() not in value:
                        room_name.set('')
            elif event == 'done':
                picker.state(['!disabled'])
                action.configure(text='Подключиться')
                action.state(['!disabled'])
            else:
                status.set(value)
                if event == 'filter_error':
                    mode.set(OFF)
        if closing and not (worker and worker.is_alive()):
            window.destroy()
        else:
            window.after(100, refresh)

    def close():
        nonlocal closing
        closing = True
        stop.set()
        window.withdraw()

    window.protocol('WM_DELETE_WINDOW', close)
    poll_rooms()
    window.after(100, refresh)
    window.mainloop()


if __name__ == '__main__':
    main()
