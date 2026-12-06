import React, { useEffect, useRef, useState } from 'react';
import { Line } from 'react-chartjs-2';
import '../components/charts/ChartConfig';
import { commonOptions } from '../components/charts/ChartConfig';

function DialGauge({ value, min, max, unit, label, color, warnThreshold, critThreshold, decimals = 1 }) {
  const canvasRef = useRef(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const dpr = window.devicePixelRatio || 1;
    canvas.width = 180 * dpr;
    canvas.height = 110 * dpr;
    const ctx = canvas.getContext('2d');
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, 180, 110);

    const cx = 90, cy = 95, r = 72;
    const SA = Math.PI * 0.8, EA = Math.PI * 2.2;
    const valNum = typeof value === 'number' ? value : parseFloat(value) || 0;
    const pct = Math.min(1, Math.max(0, (valNum - min) / (max - min || 1)));
    const VA = SA + pct * (EA - SA);

    // Track
    ctx.beginPath();
    ctx.arc(cx, cy, r, SA, EA);
    ctx.strokeStyle = 'rgba(255,255,255,0.07)';
    ctx.lineWidth = 10;
    ctx.lineCap = 'round';
    ctx.stroke();

    // Fill arc
    ctx.beginPath();
    ctx.arc(cx, cy, r, SA, VA);
    ctx.strokeStyle = color;
    ctx.lineWidth = 10;
    ctx.lineCap = 'round';
    ctx.stroke();

    // Ticks
    for (let i = 0; i <= 10; i++) {
      const a = SA + (i / 10) * (EA - SA);
      const inner = i % 5 === 0 ? r - 18 : r - 13;
      ctx.beginPath();
      ctx.moveTo(cx + inner * Math.cos(a), cy + inner * Math.sin(a));
      ctx.lineTo(cx + (r + 2) * Math.cos(a), cy + (r + 2) * Math.sin(a));
      ctx.strokeStyle = 'rgba(255,255,255,0.2)';
      ctx.lineWidth = i % 5 === 0 ? 1.5 : 0.8;
      ctx.stroke();
    }

    // Needle
    const nx = cx + (r - 14) * Math.cos(VA);
    const ny = cy + (r - 14) * Math.sin(VA);
    ctx.beginPath();
    ctx.moveTo(cx, cy);
    ctx.lineTo(nx, ny);
    ctx.strokeStyle = '#fff';
    ctx.lineWidth = 2.5;
    ctx.lineCap = 'round';
    ctx.stroke();

    // Pivot
    ctx.beginPath();
    ctx.arc(cx, cy, 5, 0, Math.PI * 2);
    ctx.fillStyle = color;
    ctx.fill();
  }, [value, min, max, color]);

  const valNum = typeof value === 'number' ? value : parseFloat(value) || 0;
  let valColor = color;
  if (critThreshold && valNum >= critThreshold) {
    valColor = 'var(--rose)';
  } else if (warnThreshold && valNum >= warnThreshold) {
    valColor = 'var(--amber)';
  }

  const formattedValue = typeof value === 'number'
    ? (decimals === 0 ? Math.round(value) : value.toFixed(decimals))
    : value;

  return (
    <div className="card gauge-wrap">
      <canvas ref={canvasRef} style={{ width: '180px', height: '110px', display: 'block' }} />
      <div className="gauge-value-display" style={{ color: valColor }}>
        {formattedValue}
      </div>
      <div className="gauge-unit-display">{unit}</div>
      <div className="gauge-label">{label}</div>
    </div>
  );
}

function FFTCanvas({ tickCount, isLive, lastVib = 0, spectrum = null, sampleRateHz = 8000 }) {
  const canvasRef = useRef(null);
  const binsRef = useRef([]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    if (!rect.width) return;

    const dpr = window.devicePixelRatio || 1;
    canvas.width = rect.width * dpr;
    canvas.height = 140 * dpr;
    const ctx = canvas.getContext('2d');
    ctx.scale(dpr, dpr);

    const w = rect.width;
    const h = 140;
    const pad = { top: 10, right: 10, bottom: 24, left: 38 };
    const cw = w - pad.left - pad.right;
    const ch = h - pad.top - pad.bottom;

    ctx.clearRect(0, 0, w, h);

    // Grid lines
    ctx.strokeStyle = 'rgba(255,255,255,0.05)';
    ctx.lineWidth = 1;
    [0, 0.25, 0.5, 0.75, 1].forEach(f => {
      const y = pad.top + ch * (1 - f);
      ctx.beginPath();
      ctx.moveTo(pad.left, y);
      ctx.lineTo(pad.left + cw, y);
      ctx.stroke();
    });

    const rateHz = spectrum?.meas_hz || sampleRateHz || 8000;
    const nyquistHz = rateHz / 2;
    const realBins = Array.isArray(spectrum?.bins) && spectrum.bins.length > 0 ? spectrum.bins : null;

    if (!isLive || !realBins) {
      ctx.fillStyle = 'rgba(255,255,255,0.4)';
      ctx.font = '12px Inter, sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText(isLive ? 'No spectrum data' : 'Hardware Disconnected — Spectrum Inactive (0.0000 m/s)', w / 2, h / 2);

      ctx.fillStyle = 'rgba(255,255,255,0.25)';
      ctx.font = '10px JetBrains Mono, monospace';
      for (let i = 0; i <= 4; i++) {
        const hz = (i / 4) * nyquistHz;
        const label = hz === 0 ? '0 Hz' : `${(hz / 1000).toFixed(1)} kHz`;
        ctx.fillText(label, pad.left + (i / 4) * cw, pad.top + ch + 16);
      }
      return;
    }

    const bins = realBins.map(v => Math.min(1.0, Math.max(0.0, v / 255.0)));

    // Bars
    const bw = (cw / bins.length) * 0.7;
    bins.forEach((v, i) => {
      const x = pad.left + (i / bins.length) * cw;
      const bh = v * ch;
      const y = pad.top + ch - bh;
      const g = ctx.createLinearGradient(0, y, 0, pad.top + ch);
      g.addColorStop(0, '#3b82f6');
      g.addColorStop(1, 'rgba(59, 130, 246, 0.1)');
      ctx.fillStyle = g;
      ctx.fillRect(x, y, bw, bh);
    });

    ctx.fillStyle = 'rgba(255,255,255,0.35)';
    ctx.font = '10px JetBrains Mono, monospace';
    for (let i = 0; i <= 4; i++) {
      const hz = (i / 4) * nyquistHz;
      const label = hz === 0 ? '0 Hz' : `${(hz / 1000).toFixed(1)} kHz`;
      ctx.fillText(label, pad.left + (i / 4) * cw, pad.top + ch + 16);
    }
  }, [tickCount, isLive, lastVib, spectrum, sampleRateHz]);

  return <canvas ref={canvasRef} style={{ width: '100%', height: '140px', display: 'block' }} />;
}

export default function LiveTelemetryView({ data = {}, kpis = {}, isConnected = false }) {
  // A node is considered live if WebSocket is connected and telemetry packets are actively arriving
  const isLive = isConnected && kpis?.burstState !== 'offline';

  // Live telemetry readings
  const lastVib = isLive ? (parseFloat(kpis?.vibRms) || 0) : 0;
  const lastAccel = isLive ? (parseFloat(kpis?.accelRms) || 0) : 0;
  const lastTemp = isLive ? (parseFloat(kpis?.temp) || 0) : 0;
  const lastRpm = isLive ? (parseInt(kpis?.rpm) || 0) : 0;

  const rawVibX = data?.vibX || [];
  const rawVibY = data?.vibY || [];
  const rawAccelX = data?.accelX || [];
  const rawTemp = data?.temp || [];
  const rawRpm = data?.rpm || [];
  const labels = data?.labels || [];

  // If disconnected, chart flatlines to zero
  const vibX = isLive ? rawVibX : rawVibX.map(() => '0.0000');
  const vibY = isLive ? rawVibY : rawVibY.map(() => '0.0000');
  const accelX = isLive ? rawAccelX : rawAccelX.map(() => '0.0000');
  const temp = isLive ? rawTemp : rawTemp.map(() => '0.0');
  const rpm = isLive ? rawRpm : rawRpm.map(() => 0);

  const combinedData = {
    labels: labels,
    datasets: [
      {
        label: 'Velocity X (m/s ×100)',
        data: vibX.map(v => (parseFloat(v || 0) * 100).toFixed(2)),
        borderColor: '#3b82f6',
        borderWidth: 2,
        tension: 0.4,
        pointRadius: 0
      },
      {
        label: 'Velocity Y (m/s ×100)',
        data: vibY.map(v => (parseFloat(v || 0) * 100).toFixed(2)),
        borderColor: '#06b6d4',
        borderWidth: 2,
        tension: 0.4,
        pointRadius: 0
      },
      {
        label: 'Accel X (m/s²)',
        data: accelX.map(a => parseFloat(a || 0).toFixed(4)),
        borderColor: '#a855f7',
        borderWidth: 2,
        tension: 0.4,
        pointRadius: 0
      },
      {
        label: 'Temperature (°C)',
        data: temp,
        borderColor: '#10b981',
        borderWidth: 2,
        tension: 0.4,
        pointRadius: 0
      }
    ]
  };

  return (
    <>
      <div>
        <div className="page-title">
          Real-Time Monitoring <span className={`badge ${isLive ? 'blue' : 'warn'}`} style={{fontSize:"11px", fontWeight:500}}>{isLive ? 'Live' : 'Standby (0 Telemetry)'}</span>
        </div>
        <div className="page-title-sub">
          {isLive ? 'Live sensor gauges updating in real time' : 'Hardware Disconnected — All real-time telemetry at zero'}
        </div>
      </div>
      
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))", gap: "16px", marginTop: "20px" }}>
        <DialGauge
          value={lastVib}
          min={0}
          max={0.015}
          decimals={4}
          unit="m/s RMS"
          label="VIBRATION VELOCITY"
          color="#3b82f6"
          warnThreshold={0.0045}
          critThreshold={0.0071}
        />

        <DialGauge
          value={lastAccel}
          min={0}
          max={15}
          decimals={2}
          unit="m/s²"
          label="ACCELERATION (dv/dt)"
          color="#a855f7"
          warnThreshold={5.0}
          critThreshold={9.8}
        />
        
        <DialGauge
          value={lastTemp}
          min={0}
          max={100}
          decimals={1}
          unit="°C"
          label="BEARING TEMP (LS5-PT100A)"
          color="#10b981"
          warnThreshold={70}
          critThreshold={85}
        />
      </div>
      
      <div className="card" style={{ marginTop: "16px" }}>
        <div className="card-header">
          <div className="card-title">Real-Time Multi-Channel Feed</div>
          <div style={{ fontSize: "12px", color: isLive ? "var(--green)" : "var(--amber)", display: "flex", alignItems: "center", gap: "6px" }}>
            <div className={`status-dot ${isLive ? 'live' : 'warn'}`}></div> 
            {isLive ? `Streaming Live (${((kpis?.spectrum?.meas_hz || kpis?.sampleRateHz || 8000) / 1000).toFixed(1)} kHz Ingest)` : 'Hardware Disconnected — Telemetry Flatline (0.0000 m/s)'}
          </div>
        </div>
        <div className="chart-wrap" style={{ height: "250px" }}>
          <div className="chart-toolbar">
            <div className="chart-legend-item"><div className="chart-legend-dot" style={{ background: "#3b82f6" }}></div>Velocity X (m/s ×100)</div>
            <div className="chart-legend-item"><div className="chart-legend-dot" style={{ background: "#06b6d4" }}></div>Velocity Y (m/s ×100)</div>
            <div className="chart-legend-item"><div className="chart-legend-dot" style={{ background: "#a855f7" }}></div>Accel X (m/s²)</div>
            <div className="chart-legend-item"><div className="chart-legend-dot" style={{ background: "#10b981" }}></div>Temperature</div>
            <div className="chart-legend-item"><div className="chart-legend-dot" style={{ background: "#f59e0b" }}></div>RPM (scaled)</div>
          </div>
          <Line options={commonOptions} data={combinedData} />
        </div>
      </div>

      <div className="card" style={{ marginTop: "16px" }}>
        <div className="card-header">
          <div className="card-title">
            Frequency Spectrum (FFT) 
            <span style={{ fontSize: "11px", color: "var(--text-secondary)", fontWeight: 400, marginLeft: "8px" }}>
              ({((kpis?.spectrum?.meas_hz || kpis?.sampleRateHz || 8000) / 1000).toFixed(2)} kHz • {((kpis?.spectrum?.meas_hz || kpis?.sampleRateHz || 8000) / 2000).toFixed(2)} kHz Nyquist • {kpis?.spectrum?.db_floor ?? -60}..0 dB)
            </span>
          </div>
          <div className={`badge ${isLive ? 'blue' : 'warn'}`}>
            {isLive ? 'Live' : 'Standby (0.0000 m/s)'}
          </div>
        </div>
        <div className="chart-wrap" style={{ height: "180px" }}>
          <FFTCanvas 
            tickCount={labels.length} 
            isLive={isLive} 
            lastVib={lastVib} 
            spectrum={kpis?.spectrum}
            sampleRateHz={kpis?.sampleRateHz}
          />
        </div>
      </div>
    </>
  );
}
