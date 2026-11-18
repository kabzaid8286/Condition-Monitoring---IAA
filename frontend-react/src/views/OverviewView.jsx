import React from 'react';
import { Line } from 'react-chartjs-2';
import { Activity, Thermometer, Zap, TrendingUp } from 'lucide-react';
import KpiCard from '../components/dashboard/KpiCard';
import { commonOptions } from '../components/charts/ChartConfig';
import { ALERT_DATA } from '../data/systemConfig';

export default function OverviewView({ kpis = {}, data = {}, isConnected = false, activeAsset = '' }) {
  const labels = data?.labels || [];
  const vibX = data?.vibX || [];
  const vibY = data?.vibY || [];
  const accelX = data?.accelX || [];
  const temp = data?.temp || [];
  const rpm = data?.rpm || [];

  const getSparklineData = (dataArray = [], color) => ({
    labels: labels.slice(-20),
    datasets: [{
      data: (dataArray || []).slice(-20),
      borderColor: color,
      tension: 0.4
    }]
  });

  const mainChartData = {
    labels: labels,
    datasets: [
      {
        label: 'Velocity (m/s ×100)',
        data: vibX.map(v => (parseFloat(v || 0) * 100).toFixed(2)),
        borderColor: '#3b82f6',
        backgroundColor: 'rgba(59, 130, 246, 0.1)',
        borderWidth: 2,
        tension: 0.4,
        fill: true,
        pointRadius: 0
      },
      {
        label: 'Temp (°C ×0.1)',
        data: temp.map(t => (parseFloat(t || 0) * 0.1).toFixed(2)),
        borderColor: '#10b981',
        borderWidth: 2,
        tension: 0.4,
        pointRadius: 0
      }
    ]
  };

  const activeAlerts = ALERT_DATA.filter(a => !a.acked).slice(0, 3);
  const now = new Date().toLocaleTimeString('en-US', { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit' });

  // Only consider offline if burstState is explicitly offline or no telemetry has arrived
  const isOffline = !kpis || kpis?.burstState === 'offline';
  const isResting = !isOffline && parseFloat(kpis?.vibRms || 0) < 0.0005;

  // Retrieve configured sampling rate for this machine from local storage parameter settings if set
  const savedMachineParams = (() => {
    try {
      const s = localStorage.getItem('condition_monitoring_machine_params');
      return s ? JSON.parse(s) : {};
    } catch {
      return {};
    }
  })();
  const configuredRate = activeAsset && savedMachineParams[activeAsset]?.samplingRate 
    ? Number(savedMachineParams[activeAsset].samplingRate) 
    : null;
  const currentSamplingRate = configuredRate || kpis?.sampleRateHz || 12800;

  return (
    <>
      <div className="page-title">Overview <span className={`badge ${isOffline ? 'warn' : 'blue'}`} style={{fontSize:"11px", fontWeight:500}}>{isOffline ? 'Standby (0 Telemetry)' : (isResting ? 'Live (Resting)' : 'Live')}</span></div>
      <div className="page-title-sub">Current Sampling Rate: {isOffline ? '0 Hz (Standby)' : `${currentSamplingRate} Hz`}</div>
      
      <div className="overview-grid" style={{marginTop:"20px"}}>
         <KpiCard title="Vibration RMS" value={kpis?.vibRms ?? '0.0000'} unit="m/s" colorClass="blue" icon={<Activity size={18} color="#3b82f6" />} chartData={getSparklineData(vibX, '#3b82f6')} trend={isOffline ? "0.0000 • Hardware Disconnected" : (isResting ? "● Accelerometer (Resting)" : "● Live Accelerometer")} trendClass={isOffline ? "neutral" : "up"} />
         <KpiCard title="Bearing Temp (PT100)" value={kpis?.temp ?? '0.0'} unit="°C" colorClass="green" icon={<Thermometer size={18} color="#10b981" />} chartData={getSparklineData(temp, '#10b981')} trend={isOffline ? "0.0 • Sensor Offline" : "● Live Probe (LS5-PT100A-3L-1.0)"} trendClass={isOffline ? "neutral" : "neutral"} />
         <KpiCard title="Anomaly Score" value={isOffline ? '0.00' : (parseFloat(kpis?.vibRms || 0) * 100).toFixed(2)} unit="/1.0" colorClass="rose" icon={<TrendingUp size={18} color="#f43f5e" />} chartData={getSparklineData(vibX.map(v => parseFloat(v || 0) * 100), '#f43f5e')} trend={isOffline ? "0.00 • Model Standby" : "● Live Anomaly Scoring"} trendClass={isOffline ? "neutral" : "down"} />
      </div>

      <div className="chart-row" style={{marginTop: "16px"}}>
        <div className="card">
          <div className="card-header">
            <div className="card-title">Live Trend — Velocity & Temperature</div>
            <div className="time-range-btns">
              <button className="time-btn active">5m</button>
              <button className="time-btn">30m</button>
              <button className="time-btn">1h</button>
            </div>
          </div>
          <div className="chart-wrap">
            <Line options={commonOptions} data={mainChartData} height={180} />
          </div>
        </div>
        <div className="card">
          <div className="card-header" style={{paddingBottom:"12px"}}>
            <div className="card-title">Recent Alerts</div>
            <div className="badge rose">{ALERT_DATA.filter(a=>!a.acked).length} Active</div>
          </div>
          <div className="alert-list">
            {activeAlerts.map(a => (
              <div key={a.id} className={`alert-item ${a.sev}`}>
                <div className="alert-sev-icon" style={{display:'flex', alignItems:'center', justifyContent:'center'}}>
                  <span className={`status-dot ${a.sev === 'critical' ? 'alarm' : a.sev === 'warning' ? 'warn' : 'ok'}`} style={{width:'8px', height:'8px'}}></span>
                </div>
                <div className="alert-body">
                  <div className="alert-title">{a.title}</div>
                  <div className="alert-desc">{a.desc}</div>
                  <div className="alert-meta">TIME: {a.time}</div>
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>

      <div className="card" style={{marginTop: "16px"}}>
        <div className="card-header" style={{paddingBottom:"12px"}}>
          <div className="card-title">Sensor Status Summary</div>
          <div style={{fontSize:"11px", color:"var(--text-secondary)", fontFamily:"'JetBrains Mono',monospace"}}>Updated: {now}</div>
        </div>
        <div className="card-body" style={{paddingTop:0}}>
          <table className="sensor-table">
            <thead>
              <tr><th>Sensor</th><th>Channel</th><th>Value</th><th>Unit</th><th>Status</th><th>Last seen</th></tr>
            </thead>
            <tbody>
              <tr><td>Drive-End Velocity</td><td className="mono">vel_de_x</td><td className="mono font-bold">{kpis.vibRms}</td><td className="mono text-muted">m/s</td><td><span className={`health-dot ${parseFloat(kpis.vibRms || 0) > 0.0071 ? 'critical' : parseFloat(kpis.vibRms || 0) > 0.0045 ? 'warning' : 'ok'}`}></span>{parseFloat(kpis.vibRms || 0) > 0.0071 ? 'CRITICAL' : parseFloat(kpis.vibRms || 0) > 0.0045 ? 'WARNING' : 'OK'}</td><td className="mono text-muted">{now}</td></tr>
              <tr><td>Non-Drive Velocity</td><td className="mono">vel_nde_y</td><td className="mono font-bold">{vibY.length > 0 ? vibY[vibY.length - 1] : '0.0000'}</td><td className="mono text-muted">m/s</td><td><span className="health-dot ok"></span>OK</td><td className="mono text-muted">{now}</td></tr>
              <tr><td>Dynamic Acceleration</td><td className="mono">accel_dyn</td><td className="mono font-bold">{kpis.accelRms || '0.0000'}</td><td className="mono text-muted">m/s²</td><td><span className={`health-dot ${Math.abs(parseFloat(kpis.accelRms || 0)) > 9.8 ? 'critical' : Math.abs(parseFloat(kpis.accelRms || 0)) > 5.0 ? 'warning' : 'ok'}`}></span>{Math.abs(parseFloat(kpis.accelRms || 0)) > 9.8 ? 'CRITICAL' : Math.abs(parseFloat(kpis.accelRms || 0)) > 5.0 ? 'WARNING' : 'OK'}</td><td className="mono text-muted">{now}</td></tr>
              <tr><td>Bearing Temp (LS5-PT100A-3L-1.0)</td><td className="mono">temp_de</td><td className="mono font-bold">{kpis.temp}</td><td className="mono text-muted">°C</td><td><span className={`health-dot ${kpis.temp > 75 ? 'critical' : kpis.temp > 65 ? 'warning' : 'ok'}`}></span>{kpis.temp > 75 ? 'CRITICAL' : kpis.temp > 65 ? 'WARNING' : 'OK'}</td><td className="mono text-muted">{now}</td></tr>
              <tr><td>Shaft Speed</td><td className="mono">rpm_shaft</td><td className="mono font-bold">{kpis.rpm}</td><td className="mono text-muted">RPM</td><td><span className={`health-dot ${kpis.rpm > 0 ? 'ok' : 'ok'}`}></span>{kpis.rpm > 0 ? 'RUNNING' : 'STOPPED'}</td><td className="mono text-muted">{now}</td></tr>
              <tr><td>Battery Level</td><td className="mono">bat_pct</td><td className="mono font-bold">{kpis.battery || '--'}%</td><td className="mono text-muted">%</td><td><span className={`health-dot ${(kpis.battery || 100) < 20 ? 'critical' : (kpis.battery || 100) < 50 ? 'warning' : 'ok'}`}></span>OK</td><td className="mono text-muted">{now}</td></tr>
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}
