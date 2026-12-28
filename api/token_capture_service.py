"""
Token 捕获后端服务
负责调用 fetch_token 目录中的模块实现 token 捕获功能
"""
import os
import sys
import socket
import shutil
import subprocess
import threading
import time
import importlib.util
from pathlib import Path
from log.log import Log

service_logger = Log("token_capture_service").logger


class TokenCaptureService:
    """Token 捕获服务"""
    
    def __init__(self, fetch_token_path):
        """
        初始化 Token 捕获服务
        
        Args:
            fetch_token_path: fetch_token 目录的绝对路径
        """
        self.fetch_token_path = fetch_token_path
        self.mitm_process = None
        self.proxy_manager = None
        self._stop_event = threading.Event()
        self._proxy_started = False
        self.cleanup_error = None

    def _find_mitmdump_cmd(self):
        """寻找可用的 mitmdump 命令或使用 python 模块兜底"""
        # 1. 尝试与当前 python 同级的可执行文件（虚拟环境常用）
        candidate = os.path.join(os.path.dirname(sys.executable), "mitmdump" + (".exe" if sys.platform == "win32" else ""))
        if os.path.exists(candidate) and os.access(candidate, os.X_OK):
            return [candidate]

        # 2. 尝试系统 PATH
        which_path = shutil.which("mitmdump")
        if which_path:
            return [which_path]

        # 3. 尝试当前项目的 .venv 目录
        project_root = os.path.abspath(os.path.join(self.fetch_token_path, "..", ".."))
        local_venv_bin = os.path.join(project_root, ".venv", "Scripts" if sys.platform == "win32" else "bin", "mitmdump" + (".exe" if sys.platform == "win32" else ""))
        if os.path.exists(local_venv_bin) and os.access(local_venv_bin, os.X_OK):
            return [local_venv_bin]

        # 打包后 sys.executable 指向 GUI 自身，不能作为 Python 解释器。
        if getattr(sys, 'frozen', False):
            return None

        # 4. 源码环境执行 mitmproxy 模块入口
        try:
            import mitmproxy
            return [sys.executable, "-c", "import sys; from mitmproxy.tools.main import mitmdump; sys.exit(mitmdump())"]
        except ImportError:
            return None
    
    def start_capture(self, status_callback=None, token_callback=None, error_callback=None):
        """
        开始捕获 token（同步方法，会阻塞直到捕获成功或出错）
        
        Args:
            status_callback: 状态更新回调函数 callback(message)
            token_callback: token 捕获成功回调函数 callback(token)
            error_callback: 错误回调函数 callback(error_message)
            
        Returns:
            str: 捕获到的 token，失败返回 None
        """
        # 每个工作线程使用独立实例。启动前发出的停止请求同样有效。
        if self._stop_event.is_set():
            return None
        service_logger.info("开始 token 捕获流程")
        token_file = None
        
        try:
            # 导入 proxy_manager
            proxy_manager_path = os.path.join(self.fetch_token_path, "proxy_manager.py")
            spec = importlib.util.spec_from_file_location("proxy_manager", proxy_manager_path)
            proxy_manager_module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(proxy_manager_module)
            ProxyManager = proxy_manager_module.ProxyManager
            
            self.proxy_manager = ProxyManager()
            
            # 检查 mitmdump 是否可用（支持 venv 绝对路径、系统 PATH 及 Python 模块兜底）
            mitmdump_cmd = self._find_mitmdump_cmd()
            if not mitmdump_cmd:
                if getattr(sys, 'frozen', False):
                    raise RuntimeError("未找到独立的 mitmdump，内置工具无法启动。系统代理未修改，请手动输入 Token。")
                raise RuntimeError("mitmdump 未找到，请先安装 mitmproxy: pip install mitmproxy")
            
            # 检查 8888 端口是否被占用
            if self._is_port_in_use(8888):
                raise RuntimeError("端口 8888 已被占用，请关闭占用该端口的程序（如其他代理软件）后重试")
            
            if self._stop_event.is_set():
                return None
            # 只有本次成功初始化的交接文件才由本次清理。初始化失败则停止。
            handoff = Path(self.fetch_token_path) / "token.txt"
            handoff.write_text("", encoding="utf-8")
            token_file = handoff
            
            # 启用代理
            if status_callback:
                status_callback("正在配置系统代理...")
            service_logger.info("正在启用系统代理 127.0.0.1:8888")
            if self._stop_event.is_set():
                return None
            # enable_proxy 中途出错也需要尝试恢复已修改的设置。
            self._proxy_started = True
            self.proxy_manager.enable_proxy(host="127.0.0.1", port=8888)
            if status_callback:
                status_callback("系统代理已配置")
            
            # 启动 mitmdump
            if status_callback:
                status_callback("正在启动 mitmproxy...")
            
            startupinfo = None
            if sys.platform == 'win32':
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            
            addon_path = os.path.join(self.fetch_token_path, "addon.py")
            cmd = mitmdump_cmd + [
                "-s", addon_path,
                "--listen-port", "8888",
                "--quiet",
                "--set", "console_eventlog_verbosity=error"
            ]
            if self._stop_event.is_set():
                return None
            self.mitm_process = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                startupinfo=startupinfo
            )
            service_logger.info(f"mitmdump 已启动, PID={self.mitm_process.pid}")
            
            # 等待 mitmproxy 证书生成并自动导入（首次运行必需）
            if self._stop_event.is_set():
                return None
            self._ensure_mitm_cert_ready(status_callback)
            if self._stop_event.is_set():
                return None
            
            if status_callback:
                status_callback("请打开 PC 微信并访问授权链接...")
                status_callback("等待捕获 UserToken...")
            
            # 监控 token.txt 文件
            last_modified = 0
            
            while True:
                # 检查是否被用户停止
                if self._stop_event.is_set():
                    service_logger.info("捕获已被用户停止")
                    return None
                
                # 检查进程是否还在运行
                if self.mitm_process.poll() is not None:
                    if not self._stop_event.is_set():
                        service_logger.error(f"mitmproxy 进程意外退出, exit code={self.mitm_process.returncode}")
                        if error_callback:
                            error_callback("mitmproxy 进程意外退出")
                    return None
                
                # 检查 token 文件是否有更新
                if os.path.exists(token_file):
                    current_modified = os.path.getmtime(token_file)
                    if current_modified != last_modified:
                        last_modified = current_modified
                        try:
                            with open(token_file, 'r', encoding='utf-8') as f:
                                token = f.read().strip()
                                if token:
                                    service_logger.info("已获取登录凭据")
                                    if status_callback:
                                        status_callback("成功捕获到 UserToken!")
                                    if token_callback:
                                        token_callback(token)
                                    return token
                        except Exception as e:
                            service_logger.error(f"读取 token 文件失败: {e}")
                            if error_callback:
                                error_callback(f"读取 token 文件失败: {e}")
                            return None
                
                self._stop_event.wait(0.5)
            
        except Exception as e:
            service_logger.error(f"捕获流程发生错误: {e}")
            if error_callback:
                error_callback(f"发生错误: {str(e)}")
            return None
        finally:
            self._cleanup()
            # 等写入进程退出后再清理，避免退出前再次写入。独立命令行工具仍按原约定输出文件。
            if token_file is not None:
                try:
                    token_file.unlink(missing_ok=True)
                except OSError as e:
                    service_logger.warning(f"未能清理临时凭据文件: {e}")
                    self.cleanup_error = (self.cleanup_error or '') + '临时凭据文件未能删除，请勿分享该目录。'
    
    def _is_port_in_use(self, port):
        """检测端口是否被占用"""
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                service_logger.warning(f"端口 {port} 已被占用")
                return True
        except OSError:
            return False
    
    def _ensure_mitm_cert_ready(self, status_callback=None):
        """等待 mitmproxy 首次运行生成证书并自动导入系统证书库"""
        cert_path = Path.home() / ".mitmproxy" / "mitmproxy-ca-cert.cer"
        deadline = time.time() + 15
        while time.time() < deadline:
            if cert_path.exists():
                break
            if self.mitm_process.poll() is not None:
                service_logger.error("mitmproxy 在生成证书前已退出")
                return
            if self._stop_event.wait(0.5):
                return
        
        if self._stop_event.is_set():
            return
        if not cert_path.exists():
            service_logger.warning(f"等待证书生成超时: {cert_path}")
            return
        
        service_logger.info(f"mitmproxy 证书已生成: {cert_path}")
        
        # 导入证书到系统证书库
        if sys.platform == "win32" and self.proxy_manager:
            try:
                if status_callback:
                    status_callback("正在导入 mitmproxy 证书...")
                self.proxy_manager._ensure_windows_mitm_cert()
                service_logger.info("mitmproxy 证书导入完成")
            except Exception as e:
                service_logger.error(f"导入 mitmproxy 证书失败: {e}")
        elif sys.platform == "darwin" and self.proxy_manager and hasattr(self.proxy_manager, "_ensure_mac_mitm_cert"):
            try:
                if status_callback:
                    status_callback("正在配置 macOS mitmproxy 证书...")
                self.proxy_manager._ensure_mac_mitm_cert()
                service_logger.info("macOS mitmproxy 证书配置完成")
            except Exception as e:
                service_logger.error(f"配置 mitmproxy 证书失败: {e}")
        elif sys.platform not in ("win32", "darwin"):
            service_logger.info("非 Windows/macOS 系统，请手动信任 mitmproxy 证书")
    
    def _cleanup(self):
        """仅由启动资源的工作线程在 finally 中调用，清理不依赖 UI 回调。"""
        problems = []
        try:
            process = self.mitm_process
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=3)
        except Exception:
            service_logger.exception("停止后台进程失败")
            problems.append("后台进程未能正常退出。")
        finally:
            if self._proxy_started:
                try:
                    self.proxy_manager.disable_proxy()
                    service_logger.info("系统代理已恢复")
                except Exception:
                    service_logger.exception("恢复系统代理失败")
                    problems.append("系统代理未能完全恢复，请检查系统网络设置。")
        if problems:
            self.cleanup_error = ''.join(problems)

    def stop(self):
        """只发出取消请求，避免启动和资源回收在不同线程交错执行。"""
        self._stop_event.set()
