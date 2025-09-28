#!/usr/bin/env python3
"""
24/7 Server Resource Monitor
Continuously monitors system resources and Minecraft server
Sends alerts and stats to Discord webhook
"""

import json
import time
import psutil
import requests
import subprocess
import os
import logging
import threading
from datetime import datetime, timedelta
from pathlib import Path
import re

# Configuration
CONFIG = {
    'discord_webhook': 'YOUR_DISCORD_WEBHOOK_URL_HERE',
    'check_interval': 30,  # seconds between resource checks
    'stats_interval': 300,  # seconds between stats reports (5 minutes)
    'minecraft_log_path': '/opt/minecraft/logs/latest.log',
    'minecraft_jar_name': 'server.jar',  # or your specific jar name
    'thresholds': {
        'cpu_warning': 80,
        'cpu_critical': 95,
        'ram_warning': 85,
        'ram_critical': 95,
        'disk_warning': 90,
        'disk_critical': 98
    },
    'log_file': '/var/log/server_monitor.log',
    'alert_cooldown': 900  # 15 minutes between same alert types
}

class ServerMonitor:
    def __init__(self):
        self.setup_logging()
        self.alert_history = {}
        self.last_stats_time = 0
        self.last_log_position = 0
        self.minecraft_pid = None
        
        # Track previous states to detect changes
        self.minecraft_was_running = None
        self.previous_player_count = 0
        
    def setup_logging(self):
        """Setup logging configuration"""
        logging.basicConfig(
            level=logging.INFO,
            format='%(asctime)s - %(levelname)s - %(message)s',
            handlers=[
                logging.FileHandler(CONFIG['log_file']),
                logging.StreamHandler()
            ]
        )
        self.logger = logging.getLogger(__name__)
        
    def send_discord_alert(self, title, message, color=0xff0000, urgent=False):
        """Send message to Discord webhook"""
        if not CONFIG['discord_webhook'] or CONFIG['discord_webhook'] == 'YOUR_DISCORD_WEBHOOK_URL_HERE':
            self.logger.warning("Discord webhook not configured")
            return
            
        # Check alert cooldown (except for urgent messages)
        if not urgent:
            alert_key = f"{title}_{message[:50]}"
            current_time = time.time()
            if alert_key in self.alert_history:
                if current_time - self.alert_history[alert_key] < CONFIG['alert_cooldown']:
                    return  # Skip this alert due to cooldown
            self.alert_history[alert_key] = current_time
            
        try:
            embed = {
                "title": title,
                "description": message,
                "color": color,
                "timestamp": datetime.utcnow().isoformat(),
                "footer": {"text": "Server Monitor"}
            }
            
            if urgent:
                embed["title"] = f"🚨 {embed['title']}"
                
            payload = {"embeds": [embed]}
            
            response = requests.post(CONFIG['discord_webhook'], json=payload, timeout=10)
            if response.status_code != 204:
                self.logger.error(f"Discord webhook failed: {response.status_code}")
                
        except Exception as e:
            self.logger.error(f"Failed to send Discord alert: {e}")
            
    def get_minecraft_pid(self):
        """Find Minecraft server process ID"""
        try:
            result = subprocess.run(['pgrep', '-f', CONFIG['minecraft_jar_name']], 
                                  capture_output=True, text=True)
            if result.stdout.strip():
                return int(result.stdout.strip())
        except Exception as e:
            self.logger.debug(f"Error finding Minecraft PID: {e}")
        return None
        
    def get_system_stats(self):
        """Get comprehensive system statistics"""
        stats = {}
        
        # CPU stats
        stats['cpu'] = {
            'percent': psutil.cpu_percent(interval=1),
            'cores': psutil.cpu_count(),
            'load_avg': os.getloadavg() if hasattr(os, 'getloadavg') else (0, 0, 0)
        }
        
        # Memory stats
        memory = psutil.virtual_memory()
        stats['memory'] = {
            'total_gb': round(memory.total / 1024**3, 2),
            'used_gb': round(memory.used / 1024**3, 2),
            'available_gb': round(memory.available / 1024**3, 2),
            'percent': memory.percent
        }
        
        # Disk stats
        disk = psutil.disk_usage('/')
        stats['disk'] = {
            'total_gb': round(disk.total / 1024**3, 2),
            'used_gb': round(disk.used / 1024**3, 2),
            'free_gb': round(disk.free / 1024**3, 2),
            'percent': round((disk.used / disk.total) * 100, 1)
        }
        
        # Network stats
        network = psutil.net_io_counters()
        stats['network'] = {
            'bytes_sent': network.bytes_sent,
            'bytes_recv': network.bytes_recv
        }
        
        # System uptime
        boot_time = datetime.fromtimestamp(psutil.boot_time())
        uptime = datetime.now() - boot_time
        stats['uptime'] = {
            'days': uptime.days,
            'hours': uptime.seconds // 3600,
            'minutes': (uptime.seconds % 3600) // 60
        }
        
        return stats
        
    def get_minecraft_stats(self):
        """Get Minecraft server specific stats"""
        self.minecraft_pid = self.get_minecraft_pid()
        
        if not self.minecraft_pid:
            return None
            
        try:
            mc_process = psutil.Process(self.minecraft_pid)
            
            stats = {
                'pid': self.minecraft_pid,
                'status': mc_process.status(),
                'cpu_percent': mc_process.cpu_percent(),
                'memory_mb': round(mc_process.memory_info().rss / 1024**2, 1),
                'threads': mc_process.num_threads(),
                'connections': len(mc_process.connections())
            }
            
            # Try to get player count from log or other methods
            stats['players'] = self.get_player_count()
            
            return stats
            
        except Exception as e:
            self.logger.error(f"Error getting Minecraft stats: {e}")
            return None
            
    def get_player_count(self):
        """Estimate player count from recent log entries"""
        try:
            if not os.path.exists(CONFIG['minecraft_log_path']):
                return 0
                
            # Read last 100 lines for recent activity
            with open(CONFIG['minecraft_log_path'], 'r') as f:
                lines = f.readlines()[-100:]
                
            players = set()
            for line in lines:
                # Look for recent chat messages or commands
                chat_match = re.search(r'<(\w+)>', line)
                if chat_match:
                    players.add(chat_match.group(1))
                    
            return len(players)
            
        except Exception as e:
            self.logger.debug(f"Error estimating player count: {e}")
            return 0
            
    def check_thresholds(self, stats):
        """Check if any thresholds are exceeded and send alerts"""
        thresholds = CONFIG['thresholds']
        alerts = []
        
        # Check CPU
        cpu_percent = stats['cpu']['percent']
        if cpu_percent >= thresholds['cpu_critical']:
            alerts.append(('🔴 Critical CPU Usage', f'CPU usage is at {cpu_percent:.1f}%', 0xff0000, True))
        elif cpu_percent >= thresholds['cpu_warning']:
            alerts.append(('🟡 High CPU Usage', f'CPU usage is at {cpu_percent:.1f}%', 0xffaa00, False))
            
        # Check Memory
        ram_percent = stats['memory']['percent']
        if ram_percent >= thresholds['ram_critical']:
            alerts.append(('🔴 Critical Memory Usage', 
                         f'Memory usage is at {ram_percent:.1f}% ({stats["memory"]["used_gb"]:.1f}GB/{stats["memory"]["total_gb"]:.1f}GB)', 
                         0xff0000, True))
        elif ram_percent >= thresholds['ram_warning']:
            alerts.append(('🟡 High Memory Usage', 
                         f'Memory usage is at {ram_percent:.1f}% ({stats["memory"]["used_gb"]:.1f}GB/{stats["memory"]["total_gb"]:.1f}GB)', 
                         0xffaa00, False))
            
        # Check Disk
        disk_percent = stats['disk']['percent']
        if disk_percent >= thresholds['disk_critical']:
            alerts.append(('🔴 Critical Disk Usage', 
                         f'Disk usage is at {disk_percent}% ({stats["disk"]["free_gb"]:.1f}GB free)', 
                         0xff0000, True))
        elif disk_percent >= thresholds['disk_warning']:
            alerts.append(('🟡 High Disk Usage', 
                         f'Disk usage is at {disk_percent}% ({stats["disk"]["free_gb"]:.1f}GB free)', 
                         0xffaa00, False))
                         
        # Send alerts
        for title, message, color, urgent in alerts:
            self.send_discord_alert(title, message, color, urgent)
            
    def check_minecraft_status(self, mc_stats):
        """Monitor Minecraft server status changes"""
        is_running = mc_stats is not None
        
        # Detect server state changes
        if self.minecraft_was_running is not None:
            if self.minecraft_was_running and not is_running:
                self.send_discord_alert('⚠️ Minecraft Server Stopped', 
                                      'Minecraft server has gone offline!', 
                                      0xff0000, True)
            elif not self.minecraft_was_running and is_running:
                self.send_discord_alert('✅ Minecraft Server Started', 
                                      'Minecraft server is now online!', 
                                      0x00ff00, True)
                                      
        self.minecraft_was_running = is_running
        
        # Check for player count changes
        if mc_stats and 'players' in mc_stats:
            current_players = mc_stats['players']
            if current_players != self.previous_player_count:
                if current_players > self.previous_player_count:
                    self.send_discord_alert('👥 Players Online', 
                                          f'Player count increased to {current_players}', 
                                          0x00aaff, False)
                self.previous_player_count = current_players
                
    def send_stats_report(self, stats, mc_stats):
        """Send periodic stats report to Discord"""
        # System stats
        uptime_str = f"{stats['uptime']['days']}d {stats['uptime']['hours']}h {stats['uptime']['minutes']}m"
        
        message = f"""**📊 System Statistics**
        
**CPU:** {stats['cpu']['percent']:.1f}% ({stats['cpu']['cores']} cores)
**Memory:** {stats['memory']['percent']:.1f}% ({stats['memory']['used_gb']:.1f}GB/{stats['memory']['total_gb']:.1f}GB)
**Disk:** {stats['disk']['percent']:.1f}% ({stats['disk']['free_gb']:.1f}GB free)
**Uptime:** {uptime_str}
**Network:** ↑{stats['network']['bytes_sent']/1024**3:.1f}GB ↓{stats['network']['bytes_recv']/1024**3:.1f}GB"""

        if mc_stats:
            message += f"""

**⛏️ Minecraft Server**
**Status:** Online ✅
**CPU:** {mc_stats['cpu_percent']:.1f}%
**Memory:** {mc_stats['memory_mb']:.1f}MB
**Players:** {mc_stats.get('players', 'Unknown')}
**Connections:** {mc_stats['connections']}"""
        else:
            message += """

**⛏️ Minecraft Server**
**Status:** Offline ❌"""
            
        self.send_discord_alert('📈 Server Report', message, 0x00ff00, False)
        
    def monitor_logs(self):
        """Monitor Minecraft logs for chat and events"""
        if not os.path.exists(CONFIG['minecraft_log_path']):
            return
            
        try:
            with open(CONFIG['minecraft_log_path'], 'r') as f:
                # Move to last known position
                f.seek(self.last_log_position)
                new_lines = f.readlines()
                self.last_log_position = f.tell()
                
                for line in new_lines:
                    line = line.strip()
                    if not line:
                        continue
                        
                    # Parse different log events
                    self.parse_log_line(line)
                    
        except Exception as e:
            self.logger.debug(f"Error monitoring logs: {e}")
            
    def parse_log_line(self, line):
        """Parse individual log lines for events"""
        current_time = datetime.now().strftime('%H:%M:%S')
        
        # Chat messages
        chat_match = re.search(r'<(\w+)> (.+)', line)
        if chat_match:
            player, message = chat_match.groups()
            self.send_discord_alert('💬 Minecraft Chat', 
                                  f'**{player}:** {message}\n*{current_time}*', 
                                  0x00aaff, False)
            return
            
        # Player joins/leaves
        if 'joined the game' in line:
            player_match = re.search(r'(\w+) joined the game', line)
            if player_match:
                player = player_match.group(1)
                self.send_discord_alert('📥 Player Joined', 
                                      f'**{player}** joined the server', 
                                      0x00ff00, False)
        elif 'left the game' in line:
            player_match = re.search(r'(\w+) left the game', line)
            if player_match:
                player = player_match.group(1)
                self.send_discord_alert('📤 Player Left', 
                                      f'**{player}** left the server', 
                                      0xff9900, False)
                                      
        # Server errors/warnings
        if '[ERROR]' in line or '[WARN]' in line:
            if 'Can\'t keep up' not in line:  # Ignore common lag warnings
                self.send_discord_alert('⚠️ Server Warning', 
                                      f'```{line[-200:]}```', 
                                      0xff9900, False)
                                      
    def run(self):
        """Main monitoring loop"""
        self.logger.info("Starting 24/7 server monitor...")
        self.send_discord_alert('🚀 Monitor Started', 
                              'Server monitoring has started!', 
                              0x00ff00, True)
        
        while True:
            try:
                current_time = time.time()
                
                # Get current stats
                system_stats = self.get_system_stats()
                minecraft_stats = self.get_minecraft_stats()
                
                # Check thresholds for alerts
                self.check_thresholds(system_stats)
                self.check_minecraft_status(minecraft_stats)
                
                # Monitor logs
                self.monitor_logs()
                
                # Send periodic stats report
                if current_time - self.last_stats_time >= CONFIG['stats_interval']:
                    self.send_stats_report(system_stats, minecraft_stats)
                    self.last_stats_time = current_time
                
                # Log current status
                mc_status = "Online" if minecraft_stats else "Offline"
                self.logger.info(f"System: CPU {system_stats['cpu']['percent']:.1f}%, "
                               f"RAM {system_stats['memory']['percent']:.1f}%, "
                               f"Disk {system_stats['disk']['percent']:.1f}% | "
                               f"Minecraft: {mc_status}")
                
                time.sleep(CONFIG['check_interval'])
                
            except KeyboardInterrupt:
                self.logger.info("Monitor stopped by user")
                self.send_discord_alert('🛑 Monitor Stopped', 
                                      'Server monitoring has been stopped', 
                                      0xff9900, True)
                break
            except Exception as e:
                self.logger.error(f"Error in monitoring loop: {e}")
                time.sleep(60)  # Wait longer on errors

if __name__ == "__main__":
    monitor = ServerMonitor()
    monitor.run()