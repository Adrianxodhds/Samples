import os
import socket
import sys
import threading
import time

CHAT_PORT = 55555
SCAN_PORT = 55556
SCAN_MSG = "LAN_CHAT_PING"
RESET = "\033[0m"

COLORS = {
    "white": "\033[97m",
    "red": "\033[91m",
    "green": "\033[92m",
    "yellow": "\033[93m",
    "blue": "\033[94m",
    "magenta": "\033[95m",
    "cyan": "\033[96m",
}

if os.name == "nt":
    os.system("")
    import msvcrt
else:
    import termios
    import tty

clients = []       # [sock, name, color_code, ip]
banned_names = set()
banned_ips = set()
host_name = ""
server_running = False
server_tcp = None
lock = threading.Lock()


def clear():
    os.system("cls" if os.name == "nt" else "clear")


def get_key():
    if not sys.stdin.isatty():
        return None
    if os.name == "nt":
        ch = msvcrt.getch()
        if ch in (b"\x00", b"\xe0"):
            ch2 = msvcrt.getch()
            if ch2 == b"H":
                return "UP"
            if ch2 == b"P":
                return "DOWN"
        elif ch == b"\r":
            return "ENTER"
        elif ch == b"\x1b":
            return "ESC"
        return ""
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        ch = sys.stdin.read(1)
        if ch == "\x1b":
            if sys.stdin.read(1) == "[":
                ch3 = sys.stdin.read(1)
                if ch3 == "A":
                    return "UP"
                if ch3 == "B":
                    return "DOWN"
            return "ESC"
        if ch in ("\r", "\n"):
            return "ENTER"
        return ""
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def menu(title, items, info=""):
    if not sys.stdin.isatty():
        clear()
        print(f"=== {title} ===")
        if info:
            print(info)
        for i, item in enumerate(items, 1):
            print(f"{i}. {item}")
        print("0. Back")
        ans = input("Choice: ").strip()
        if ans == "0":
            return -1
        return int(ans) - 1 if ans.isdigit() and 1 <= int(ans) <= len(items) else 0

    idx = 0
    while True:
        clear()
        print("=" * 46)
        print(title)
        if info:
            print(info)
        print("=" * 46)
        for i, item in enumerate(items):
            print(f"  > [{item}]" if i == idx else f"    {item}")
        print("=" * 46)
        print("Up/Down = move | Enter = select | ESC = back")
        key = get_key()
        if key == "UP":
            idx = (idx - 1) % len(items)
        elif key == "DOWN":
            idx = (idx + 1) % len(items)
        elif key == "ENTER":
            return idx
        elif key == "ESC":
            return -1


def send_all(msg, skip_sock=None):
    raw = (msg + "\n").encode("utf-8")
    with lock:
        for item in list(clients):
            sock = item[0]
            if sock == skip_sock:
                continue
            try:
                sock.sendall(raw)
            except OSError:
                pass


def remove_client(sock, text="left the chat"):
    removed_name = None
    with lock:
        for i, item in enumerate(clients):
            if item[0] == sock:
                removed_name = item[1]
                clients.pop(i)
                break
    try:
        sock.close()
    except OSError:
        pass
    if removed_name and server_running:
        send_all(f"[SYSTEM] {removed_name} {text}.")


def scan_worker(room_name, password, port):
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        udp.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    except OSError:
        pass
    try:
        udp.bind(("", SCAN_PORT))
    except OSError:
        udp.close()
        return
    udp.settimeout(0.5)

    while server_running:
        try:
            data, addr = udp.recvfrom(1024)
            if data.decode("utf-8", errors="ignore").strip() == SCAN_MSG:
                locked = "1" if password else "0"
                reply = f"LAN_CHAT_OK|{room_name}|{port}|{locked}".encode("utf-8")
                udp.sendto(reply, addr)
        except socket.timeout:
            continue
        except OSError:
            break
    udp.close()


def client_worker(sock, addr, room_name, password):
    global host_name
    ip = addr[0]
    try:
        if ip in banned_ips:
            sock.sendall(b"BANNED\n")
            sock.close()
            return

        f = sock.makefile("r", encoding="utf-8", errors="ignore")
        if password:
            sock.sendall(b"PASS_REQ\n")
            for left in (2, 1, 0):
                guess = f.readline()
                if not guess:
                    sock.close()
                    return
                if guess.strip() == password:
                    sock.sendall(b"PASS_OK\n")
                    break
                if left > 0:
                    sock.sendall(f"PASS_BAD|{left}\n".encode("utf-8"))
                else:
                    sock.sendall(b"PASS_FAIL\n")
                    sock.close()
                    return
        else:
            sock.sendall(b"PASS_OK\n")

        meta = f.readline()
        if not meta:
            sock.close()
            return

        parts = meta.strip().split("|", 1)
        name = parts[0].strip()[:20] or f"User_{addr[1]}"
        color = COLORS.get(parts[1].strip().lower() if len(parts) > 1 else "white", COLORS["white"])

        if name.lower() in banned_names:
            sock.sendall(b"BANNED\n")
            sock.close()
            return

        with lock:
            if ip == "127.0.0.1" and not host_name:
                host_name = name
            clients.append([sock, name, color, ip])

        sock.sendall(f"Welcome to {room_name}! Type /help or /menu.\n".encode("utf-8"))
        send_all(f"[SYSTEM] {name} joined.")

        is_host = ip == "127.0.0.1" or (host_name and name.lower() == host_name.lower())

        for line in f:
            if not server_running:
                break
            msg = line.strip()
            if not msg:
                continue

            low = msg.lower()
            if low == "/exit":
                break
            if low == "/online":
                with lock:
                    names = ", ".join(c[1] for c in clients) or "none"
                sock.sendall(f"[CHAT] Online: {names}\n".encode("utf-8"))
            elif low == "/gg":
                send_all(f"{color}{name}{RESET}: GG WP!")
            elif low.startswith(("/kick ", "/ban ", "/unban ", "/bans")):
                if not is_host:
                    sock.sendall(b"[SYSTEM] Host only.\n")
                    continue
                if low == "/bans":
                    bans = ", ".join(sorted(banned_names)) or "none"
                    sock.sendall(f"[SYSTEM] Banned: {bans}\n".encode("utf-8"))
                elif low.startswith("/unban "):
                    target = msg.split(" ", 1)[1].strip().lower()
                    if target in banned_names:
                        banned_names.remove(target)
                        sock.sendall(f"[SYSTEM] Unbanned {target}.\n".encode("utf-8"))
                    else:
                        sock.sendall(b"[SYSTEM] Name not banned.\n")
                else:
                    do_ban = low.startswith("/ban ")
                    target = msg.split(" ", 1)[1].strip()
                    if not target or target.lower() == name.lower():
                        sock.sendall(b"[SYSTEM] Invalid target.\n")
                        continue
                    found = None
                    with lock:
                        for c in clients:
                            if c[1].lower() == target.lower():
                                found = c
                                break
                    if not found:
                        sock.sendall(b"[SYSTEM] User not online.\n")
                        continue
                    if do_ban:
                        banned_names.add(found[1].lower())
                        if found[3] != "127.0.0.1":
                            banned_ips.add(found[3])
                    try:
                        found[0].sendall(b"[SYSTEM] Removed from chat.\n")
                    except OSError:
                        pass
                    remove_client(found[0], "was banned" if do_ban else "was kicked")
            else:
                send_all(f"{color}{name}{RESET}: {msg}")
    except Exception:
        pass
    finally:
        remove_client(sock)


def server_worker(room_name, password, port):
    global server_running, server_tcp
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("0.0.0.0", port))
        sock.listen()
        sock.settimeout(0.6)
    except OSError:
        server_running = False
        sock.close()
        return

    server_tcp = sock
    threading.Thread(target=scan_worker, args=(room_name, password, port), daemon=True).start()

    while server_running:
        try:
            conn, addr = sock.accept()
            threading.Thread(target=client_worker, args=(conn, addr, room_name, password), daemon=True).start()
        except socket.timeout:
            continue
        except OSError:
            break

    try:
        sock.close()
    except OSError:
        pass


def start_server(room_name, password, port):
    global server_running, host_name
    if server_running:
        return
    host_name = ""
    server_running = True
    threading.Thread(target=server_worker, args=(room_name, password, port), daemon=True).start()


def stop_server():
    global server_running, server_tcp
    server_running = False
    if server_tcp:
        try:
            server_tcp.close()
        except OSError:
            pass
    with lock:
        for c in list(clients):
            try:
                c[0].close()
            except OSError:
                pass
        clients.clear()


def find_servers():
    clear()
    print("Scanning LAN...")
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        udp.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    except OSError:
        pass
    udp.settimeout(0.3)

    for dst in [("<broadcast>", SCAN_PORT), ("127.0.0.1", SCAN_PORT)]:
        try:
            udp.sendto(SCAN_MSG.encode("utf-8"), dst)
        except OSError:
            pass

    found = []
    seen = set()
    end = time.time() + 1.5
    while time.time() < end:
        try:
            data, addr = udp.recvfrom(1024)
            msg = data.decode("utf-8", errors="ignore").strip()
            if msg.startswith("LAN_CHAT_OK|"):
                _, name, port_s, locked_s = msg.split("|", 3)
                key = (addr[0], int(port_s))
                if key not in seen:
                    seen.add(key)
                    found.append({
                        "name": name,
                        "ip": addr[0],
                        "port": int(port_s),
                        "locked": locked_s == "1",
                    })
        except socket.timeout:
            continue
        except OSError:
            break
    udp.close()
    return found


def chat_loop(host, port, name, color_name, room_name, is_host):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(4.0)
    try:
        sock.connect((host, port))
    except OSError:
        print("\nCannot connect.")
        input("Press Enter...")
        return

    sock.settimeout(None)
    f = sock.makefile("r", encoding="utf-8", errors="ignore")
    first = f.readline().strip()

    if first == "BANNED":
        print("\nYou are banned.")
        sock.close()
        input("Press Enter...")
        return

    if first == "PASS_REQ":
        while True:
            pw = input("Password: ").strip()
            sock.sendall((pw + "\n").encode("utf-8"))
            res = f.readline().strip()
            if res == "PASS_OK":
                break
            if res.startswith("PASS_BAD|"):
                print(f"Wrong password. Tries left: {res.split('|', 1)[1]}")
            else:
                print("Access denied.")
                sock.close()
                input("Press Enter...")
                return

    sock.sendall(f"{name}|{color_name}\n".encode("utf-8"))
    running = threading.Event()
    running.set()

    def recv_loop():
        while running.is_set():
            try:
                line = f.readline()
                if not line:
                    if running.is_set():
                        print("\nDisconnected.")
                        running.clear()
                    break
                if running.is_set():
                    print(line.rstrip("\r\n"))
            except OSError:
                break

    threading.Thread(target=recv_loop, daemon=True).start()
    print(f"\nJoined {room_name} as {name}. Type /help or /menu.\n")

    while running.is_set():
        try:
            text = input()
        except (EOFError, KeyboardInterrupt):
            break
        if not running.is_set():
            break

        low = text.strip().lower()
        if low == "/help":
            print("/menu, /online, /gg, /exit" + (" | /kick name, /ban name, /unban name, /bans" if is_host else ""))
        elif low == "/menu":
            pick = menu("QUICK MENU", ["Online users", "Send GG WP", "Back to chat", "Leave chat"])
            clear()
            if pick == 0:
                sock.sendall(b"/online\n")
            elif pick == 1:
                sock.sendall(b"/gg\n")
            elif pick == 3:
                try:
                    sock.sendall(b"/exit\n")
                except OSError:
                    pass
                break
        elif low == "/exit":
            try:
                sock.sendall(b"/exit\n")
            except OSError:
                pass
            break
        else:
            try:
                sock.sendall((text + "\n").encode("utf-8"))
            except OSError:
                break

    running.clear()
    try:
        sock.close()
    except OSError:
        pass


def settings(name, color_name):
    while True:
        pick = menu("SETTINGS", ["Change name", "Change name color", "Back"], f"Name: {name or 'none'} | Color: {color_name}")
        if pick in (2, -1):
            return name, color_name
        if pick == 0:
            clear()
            new_name = input("New name: ").strip()
            if new_name:
                name = new_name
        elif pick == 1:
            names = list(COLORS.keys())
            c_pick = menu("NAME COLOR", [c.title() for c in names] + ["Back"], f"Current: {color_name}")
            if 0 <= c_pick < len(names):
                color_name = names[c_pick]


def main():
    name = ""
    color_name = "cyan"
    srv_port = CHAT_PORT

    try:
        while True:
            status = "Server: ON" if server_running else "Server: OFF"
            items = [
                "Find LAN servers",
                "Stop server" if server_running else "Host server",
                "Settings",
                "Exit",
            ]
            pick = menu("LAN CHAT", items, f"Name: {name or 'none'} | {status}")

            if pick in (3, -1):
                break
            if pick == 2:
                name, color_name = settings(name, color_name)
            elif pick == 1:
                if server_running:
                    stop_server()
                else:
                    clear()
                    room = input("Room name [LAN Chat]: ").strip() or "LAN Chat"
                    pw = input("Password (blank = none): ").strip()
                    p_str = input(f"Port [{CHAT_PORT}]: ").strip()
                    srv_port = int(p_str) if p_str.isdigit() else CHAT_PORT
                    start_server(room, pw, srv_port)
                    if not name:
                        name = input("Your name: ").strip() or "Host"
                    if input("Join room now? (y/n) [y]: ").strip().lower() in ("", "y", "yes"):
                        chat_loop("127.0.0.1", srv_port, name, color_name, room, True)
            elif pick == 0:
                if not name:
                    clear()
                    name = input("Your name: ").strip() or "Player"
                servers = find_servers()
                if not servers:
                    print("\nNo servers found.")
                    input("Press Enter...")
                    continue
                labels = [f"[{'LOCKED' if s['locked'] else 'OPEN'}] {s['name']}" for s in servers] + ["Back"]
                s_pick = menu("LAN SERVERS", labels)
                if 0 <= s_pick < len(servers):
                    s = servers[s_pick]
                    chat_loop(s["ip"], s["port"], name, color_name, s["name"], server_running and s["port"] == srv_port)
    finally:
        stop_server()
        clear()


if __name__ == "__main__":
    main()