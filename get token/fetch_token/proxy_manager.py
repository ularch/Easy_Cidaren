import platform
import subprocess
import re
import os
from pathlib import Path
from log.log import Log

if platform.system() == "Windows":
    import winreg

# init log
proxy_logger = Log("proxy_manager")


class ProxyManager:
    def __init__(self):
        self.os = platform.system()
        self.original_settings = {}  # 保存原始代理设置

    def _get_network_services(self):
        """获取 macOS 网络服务列表"""
        output = subprocess.check_output(
            ["networksetup", "-listallnetworkservices"],
            text=True
        )
        return [s for s in output.splitlines()[1:] if not s.startswith("*")]

    def _get_proxy_info(self, service):
        """获取指定服务的当前代理设置"""
        try:
            # 获取 HTTP 代理
            web_output = subprocess.check_output(
                ["networksetup", "-getwebproxy", service],
                text=True
            )
            # 获取 HTTPS 代理
            secure_output = subprocess.check_output(
                ["networksetup", "-getsecurewebproxy", service],
                text=True
            )

            web_enabled = "Enabled: Yes" in web_output
            secure_enabled = "Enabled: Yes" in secure_output

            web_host = re.search(r'Server: (.+)', web_output)
            web_port = re.search(r'Port: (\d+)', web_output)
            secure_host = re.search(r'Server: (.+)', secure_output)
            secure_port = re.search(r'Port: (\d+)', secure_output)

            return {
                'web_enabled': web_enabled,
                'web_host': web_host.group(1).strip() if web_host else '',
                'web_port': web_port.group(1) if web_port else '',
                'secure_enabled': secure_enabled,
                'secure_host': secure_host.group(1).strip() if secure_host else '',
                'secure_port': secure_port.group(1) if secure_port else '',
            }
        except:
            return None

    def _get_linux_proxy_env(self):
        """获取 Linux 当前的代理环境变量"""
        return {key: os.environ.get(key) for key in
                ('http_proxy', 'https_proxy', 'HTTP_PROXY', 'HTTPS_PROXY')}

    def _get_windows_proxy_settings(self):
        """获取 Windows 当前的代理设置"""
        try:
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
                0,
                winreg.KEY_READ
            )

            try:
                proxy_enable, _ = winreg.QueryValueEx(key, "ProxyEnable")
            except FileNotFoundError:
                proxy_enable = 0

            try:
                proxy_server, _ = winreg.QueryValueEx(key, "ProxyServer")
            except FileNotFoundError:
                proxy_server = ""

            try:
                proxy_override, _ = winreg.QueryValueEx(key, "ProxyOverride")
            except FileNotFoundError:
                proxy_override = ""

            winreg.CloseKey(key)

            return {
                'enabled': bool(proxy_enable),
                'server': proxy_server,
                'override': proxy_override
            }
        except Exception as e:
            proxy_logger.logger.error(f"读取代理设置失败: {e}")
            return None

    def _set_windows_proxy_settings(self, enabled, server="", override="<local>"):
        """设置 Windows 代理"""
        try:
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
                0,
                winreg.KEY_WRITE
            )

            winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 1 if enabled else 0)
            winreg.SetValueEx(key, "ProxyServer", 0, winreg.REG_SZ, server)
            winreg.SetValueEx(key, "ProxyOverride", 0, winreg.REG_SZ, override)

            winreg.CloseKey(key)

            # 通知系统代理设置已更改
            import ctypes
            INTERNET_OPTION_SETTINGS_CHANGED = 39
            INTERNET_OPTION_REFRESH = 37
            internet_set_option = ctypes.windll.Wininet.InternetSetOptionW
            internet_set_option(0, INTERNET_OPTION_SETTINGS_CHANGED, 0, 0)
            internet_set_option(0, INTERNET_OPTION_REFRESH, 0, 0)

            return True
        except Exception as e:
            proxy_logger.logger.error(f"设置代理失败: {e}")
            return False

    def _windows_store_has_cert(self, store_name):
        """检测指定证书存储是否已有 mitmproxy 证书"""
        try:
            ps_cmd = (
                f"(Get-ChildItem -Path Cert:\\CurrentUser\\{store_name} "
                f"| Where-Object {{$_.Subject -like '*mitmproxy*'}} | Measure).Count"
            )
            result = subprocess.run(
                ["powershell", "-NoLogo", "-NoProfile", "-Command", ps_cmd],
                capture_output=True,
                text=True,
                check=True,
                timeout=10
            )
            return int(result.stdout.strip() or "0") > 0
        except Exception:
            return False

    def _ensure_windows_mitm_cert(self):
        """自动导入 mitmproxy 证书到 Windows 系统"""
        cert_path = Path.home() / ".mitmproxy" / "mitmproxy-ca-cert.cer"
        if not cert_path.exists():
            proxy_logger.logger.warning("未找到 mitmproxy 证书，将在首次运行 mitmdump 时自动生成")
            return

        for store in ("Root", "CA"):
            if self._windows_store_has_cert(store):
                continue
            try:
                subprocess.run(
                    ["certutil", "-addstore", "-f", "-user", store, str(cert_path)],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.STDOUT,
                    timeout=10
                )
                proxy_logger.logger.info(f"已将 mitmproxy 证书导入 CurrentUser\\{store}")
            except subprocess.CalledProcessError:
                proxy_logger.logger.warning(f"导入证书到 {store} 失败，可手动执行：certutil -addstore -f -user {store} \"{cert_path}\"")
    def _ensure_mac_mitm_cert(self):
        """检测并导入 mitmproxy 证书到 macOS 用户钥匙串"""
        cert_path = Path.home() / ".mitmproxy" / "mitmproxy-ca-cert.pem"
        if not cert_path.exists():
            cert_path = Path.home() / ".mitmproxy" / "mitmproxy-ca-cert.cer"
        if not cert_path.exists():
            proxy_logger.logger.warning("未找到 mitmproxy 证书")
            return

        keychain_path = str(Path.home() / "Library" / "Keychains" / "login.keychain-db")
        try:
            # 检查是否已配置 SSL 信任
            trust_check = subprocess.run(
                ["security", "dump-trust-settings"],
                capture_output=True,
                text=True
            )
            if "mitmproxy" in trust_check.stdout and "SSL" in trust_check.stdout:
                proxy_logger.logger.info("macOS 中已正确信任 mitmproxy SSL 证书")
                return

            subprocess.run(
                ["security", "add-trusted-cert", "-r", "trustRoot", "-p", "ssl", "-k", keychain_path, str(cert_path)],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10
            )
            proxy_logger.logger.info("已将 mitmproxy 证书导入 macOS 用户钥匙串并信任 SSL")
        except Exception as e:
            proxy_logger.logger.warning(f"配置 macOS 证书信任失败: {e}")

    def enable_proxy(self, host="127.0.0.1", port=8888):
        proxy_logger.logger.info("启用系统代理...")

        if self.os == "Darwin":
            self._ensure_mac_mitm_cert()
            services = self._get_network_services()

            # 保存当前代理设置
            saved = {service: self._get_proxy_info(service) for service in services}
            if any(settings is None for settings in saved.values()):
                raise RuntimeError("无法备份网络服务的原代理设置，已取消操作")
            self.original_settings = saved

            # 设置新代理
            for service in services:
                subprocess.run(
                    ["networksetup", "-setwebproxy", service, host, str(port)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False
                )
                subprocess.run(
                    ["networksetup", "-setsecurewebproxy", service, host, str(port)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False
                )

        elif self.os == "Windows":
            # 先确保证书已导入
            self._ensure_windows_mitm_cert()

            # 保存当前代理设置
            previous = self._get_windows_proxy_settings()
            if previous is None:
                raise RuntimeError("无法读取原代理设置，已取消操作")
            self.original_settings['windows'] = previous

            # 设置新代理
            proxy_server = f"{host}:{port}"
            if not self._set_windows_proxy_settings(enabled=True, server=proxy_server):
                raise RuntimeError("修改系统代理失败")
            proxy_logger.logger.info(f"已设置系统代理: {proxy_server}")

        elif self.os == "Linux":
            # 保存当前环境变量
            self.original_settings['linux_env'] = self._get_linux_proxy_env()

            # 设置新的代理环境变量
            proxy_url = f"http://{host}:{port}"
            os.environ['http_proxy'] = proxy_url
            os.environ['https_proxy'] = proxy_url
            os.environ['HTTP_PROXY'] = proxy_url
            os.environ['HTTPS_PROXY'] = proxy_url

            proxy_logger.logger.info(f"已设置代理环境变量: {proxy_url}")

    def disable_proxy(self):
        """只还原有备份的设置。某个服务恢复失败时，继续处理其余服务并报告失败。"""
        if not self.original_settings:
            return
        if self.os == "Darwin":
            failures = []
            for service, settings in self.original_settings.items():
                for name, kind in (("web", "webproxy"), ("secure", "securewebproxy")):
                    host, port = settings[name + '_host'], settings[name + '_port']
                    enabled = settings[name + '_enabled']
                    commands = []
                    if host and port:
                        commands.append(["networksetup", "-set" + kind, service, host, port])
                    elif enabled:
                        failures.append(service)
                    if not enabled:
                        commands.append(["networksetup", "-set" + kind + "state", service, "off"])
                    for cmd in commands:
                        try:
                            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                           check=True, timeout=5)
                        except (OSError, subprocess.SubprocessError):
                            failures.append(service)
            if failures:
                raise RuntimeError("未能恢复部分网络服务的代理设置")
        elif self.os == "Windows":
            saved = self.original_settings.get('windows')
            if not saved or not self._set_windows_proxy_settings(**saved):
                raise RuntimeError("未能恢复 Windows 原代理设置")
        elif self.os == "Linux":
            for key, value in self.original_settings.get('linux_env', {}).items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        self.original_settings.clear()
        proxy_logger.logger.info("代理已恢复")
