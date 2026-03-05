import json
import os
import subprocess
import threading
from flask import Flask, render_template, request, jsonify

app = Flask(__name__)
CONFIG_FILE = os.path.join(os.path.dirname(__file__), 'services.json')

def get_pid_by_port(port):
    """通过端口获取PID"""
    try:
        result = subprocess.run(
            f'netstat -ano | findstr :{port}',
            shell=True,
            capture_output=True,
            text=True
        )
        lines = result.stdout.strip().split('\n')
        for line in lines:
            if f':{port}' in line and 'LISTENING' in line:
                parts = line.split()
                if parts:
                    return parts[-1]  # PID在最后一列
        return None
    except Exception:
        return None

def load_services():
    """加载服务配置"""
    if os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    return []

def save_services(services):
    """保存服务配置"""
    with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
        json.dump(services, f, ensure_ascii=False, indent=2)

def get_windows_service_status(service_name):
    """获取Windows服务状态"""
    try:
        result = subprocess.run(
            f'sc query {service_name}',
            shell=True,
            capture_output=True,
            text=True
        )
        output = result.stdout
        if 'RUNNING' in output:
            return 'running'
        elif 'STOPPED' in output:
            return 'stopped'
        else:
            return 'unknown'
    except Exception:
        return 'unknown'

def get_process_status(process_name):
    """获取进程状态"""
    try:
        result = subprocess.run(
            f'tasklist /FI "IMAGENAME eq {process_name}" /NH',
            shell=True,
            capture_output=True,
            text=True
        )
        if process_name.lower() in result.stdout.lower():
            return 'running'
        return 'stopped'
    except Exception:
        return 'unknown'

def check_service_status(service):
    """检查单个服务的真实状态"""
    service_type = service.get('type', 'process')

    if service_type == 'windows_service':
        # 从启动命令中提取服务名称 (net start MySQL80 -> MySQL80)
        start_cmd = service.get('start_command', '')
        if 'net start' in start_cmd:
            service_name = start_cmd.split('net start', 1)[1].strip()
            return get_windows_service_status(service_name)
        return 'unknown'
    else:
        # 优先使用端口检测
        port = service.get('port')
        if port:
            pid = get_pid_by_port(port)
            if pid:
                return 'running'
            return 'stopped'
        # 回退到进程名检测
        start_cmd = service.get('start_command', '')
        if '.exe' in start_cmd.lower():
            parts = start_cmd.split()
            for part in parts:
                if part.lower().endswith('.exe'):
                    process_name = os.path.basename(part)
                    return get_process_status(process_name)
        return 'unknown'

def get_service_status_list(services):
    """获取所有服务的状态"""
    result = []
    for service in services:
        status = check_service_status(service)
        service_copy = service.copy()
        service_copy['status'] = status

        # 获取PID
        port = service.get('port')
        pid = get_pid_by_port(port) if port else None
        service_copy['pid'] = pid

        result.append(service_copy)
    return result

def run_command_async(command):
    """异步执行命令"""
    def target():
        try:
            subprocess.run(command, shell=True, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW)
        except subprocess.CalledProcessError as e:
            print(f"命令执行失败: {e}")
    thread = threading.Thread(target=target)
    thread.start()

@app.route('/favicon.ico')
def favicon():
    """favicon图标"""
    import os
    return app.send_static_file('favicon.ico')

@app.route('/')
def index():
    """首页"""
    services = load_services()
    return render_template('index.html', services=services)

@app.route('/api/services')
def get_services():
    """获取所有服务及其状态"""
    services = load_services()
    services_with_status = get_service_status_list(services)
    return jsonify(services_with_status)

@app.route('/api/service/<service_id>/start', methods=['POST'])
def start_service(service_id):
    """启动单个服务"""
    services = load_services()
    service = next((s for s in services if s['id'] == service_id), None)
    if not service:
        return jsonify({'success': False, 'message': '服务不存在'})

    try:
        subprocess.Popen(service['start_command'], shell=True, creationflags=subprocess.CREATE_NO_WINDOW)
        return jsonify({'success': True, 'message': f'{service["name"]} 启动成功'})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)})

@app.route('/api/service/<service_id>/stop', methods=['POST'])
def stop_service(service_id):
    """停止单个服务"""
    services = load_services()
    service = next((s for s in services if s['id'] == service_id), None)
    if not service:
        return jsonify({'success': False, 'message': '服务不存在'})

    try:
        port = service.get('port')
        if not port:
            return jsonify({'success': False, 'message': '未配置端口'})

        pid = get_pid_by_port(port)
        if pid:
            subprocess.run(f'taskkill /F /PID {pid}', shell=True, creationflags=subprocess.CREATE_NO_WINDOW)
            return jsonify({'success': True, 'message': f'{service["name"]} 已停止(PID: {pid})'})
        return jsonify({'success': False, 'message': '未找到进程'})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)})

@app.route('/api/services/start_all', methods=['POST'])
def start_all_services():
    """批量启动所有已启用服务"""
    services = load_services()
    started = []
    for service in services:
        if service.get('enabled', True):
            try:
                subprocess.Popen(service['start_command'], shell=True, creationflags=subprocess.CREATE_NO_WINDOW)
                started.append(service['name'])
            except Exception as e:
                pass
    return jsonify({'success': True, 'message': f'已启动 {len(started)} 个服务: {", ".join(started)}'})

@app.route('/api/services/stop_all', methods=['POST'])
def stop_all_services():
    """批量停止所有服务"""
    services = load_services()
    stopped = []
    for service in services:
        port = service.get('port')
        if not port:
            continue
        pid = get_pid_by_port(port)
        if pid:
            try:
                subprocess.run(f'taskkill /F /PID {pid}', shell=True, creationflags=subprocess.CREATE_NO_WINDOW)
                stopped.append(service['name'])
            except Exception:
                pass
    return jsonify({'success': True, 'message': f'已停止 {len(stopped)} 个服务'})

@app.route('/api/service/<service_id>', methods=['PUT'])
def update_service(service_id):
    """更新服务配置"""
    data = request.json
    services = load_services()
    for i, service in enumerate(services):
        if service['id'] == service_id:
            services[i].update(data)
            save_services(services)
            return jsonify({'success': True, 'message': '服务配置已更新'})
    return jsonify({'success': False, 'message': '服务不存在'})

@app.route('/api/service', methods=['POST'])
def add_service():
    """新增服务"""
    data = request.json
    services = load_services()

    # 生成唯一ID
    service_id = data.get('id', data['name'].lower().replace(' ', '_'))
    if any(s['id'] == service_id for s in services):
        return jsonify({'success': False, 'message': '服务ID已存在'})

    new_service = {
        'id': service_id,
        'name': data['name'],
        'type': data.get('type', 'process'),
        'start_command': data.get('start_command', ''),
        'stop_command': data.get('stop_command', ''),
        'enabled': data.get('enabled', True)
    }
    services.append(new_service)
    save_services(services)
    return jsonify({'success': True, 'message': '服务已添加'})

@app.route('/api/service/<service_id>', methods=['DELETE'])
def delete_service(service_id):
    """删除服务"""
    services = load_services()
    services = [s for s in services if s['id'] != service_id]
    save_services(services)
    return jsonify({'success': True, 'message': '服务已删除'})

if __name__ == '__main__':
    # 创建模板目录
    template_dir = os.path.join(os.path.dirname(__file__), 'templates')
    os.makedirs(template_dir, exist_ok=True)
    app.run(debug=True, port=5000)
