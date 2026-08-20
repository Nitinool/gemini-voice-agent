/**
 * voice-agent-demo 前端 — 单角色（豆包）
 * Plasma 固定金色配色，左侧 sidebar 会话列表 + 消息历史 + settings.
 */

import { useMemo } from 'react';
import {
  PipecatAppBase,
  FullScreenContainer,
  ControlBar,
  ControlBarDivider,
  ConnectButton,
  UserAudioControl,
  UserVideoControl,
  TranscriptOverlay,
  type PipecatBaseChildProps,
} from '@pipecat-ai/voice-ui-kit';
import { Plasma, type PlasmaConfig } from '@pipecat-ai/voice-ui-kit/webgl';

import { PLASMA_COLORS } from './config';
import { HistorySidebar } from './components/HistorySidebar';
import { ServerMessageSubscriber } from './components/ServerMessageSubscriber';
import { AgentStateProvider } from './hooks/AgentStateContext';
import { SessionActivator } from './components/SessionActivator';
import { SendTextInput } from './components/SendTextInput';
import { StatusOverlay } from './components/StatusOverlay';
import { PersonaKaraokeOverlay } from './components/PersonaKaraokeOverlay';
import { LatencyBadge } from './components/LatencyBadge';

/** Plasma 全屏背景层（固定金色配色）.*/
function PlasmaBackground() {
  const initialConfig = useMemo<PlasmaConfig>(() => {
    const [c1, c2, c3] = PLASMA_COLORS;
    return {
      useCustomColors: true,
      color1: c1,
      color2: c2,
      color3: c3,
      colorCycleSpeed: 1.0,
    };
  }, []);

  return (
    <Plasma
      className="app-plasma"
      initialConfig={initialConfig}
      fallbackContent={<div className="app-plasma-fallback" />}
    />
  );
}

export default function App() {
  // 从 URL 读目标 agent/session，通过 offer URL 的 query param 传给后端，
  // 让后端在 Gemini 连接前激活正确的会话（避免 Gemini seed 错会话）
  const urlParams = new URLSearchParams(window.location.search);
  const targetSession = urlParams.get('session') || '';
  const targetAgent = urlParams.get('agent') || '';
  const offerEndpoint = `/api/offer?session=${encodeURIComponent(targetSession)}&agent=${encodeURIComponent(targetAgent)}`;

  return (
    <FullScreenContainer>
      <PipecatAppBase
        transportType="smallwebrtc"
        connectParams={{ webrtcRequestParams: { endpoint: offerEndpoint } }}
        clientOptions={{ enableMic: true, enableCam: false }}
        connectOnMount
      >
        {({ handleConnect, handleDisconnect }: PipecatBaseChildProps) => (
          <AgentStateProvider>
            <div className="app-shell">
              <ServerMessageSubscriber />
              <SessionActivator />
            <HistorySidebar />
            <main className="app-main">
              <PlasmaBackground />
              <div className="top-bar">
                <LatencyBadge />
                <div className="slogan">
                  <span className="slogan-text">The innovation to move this world</span>
                </div>
              </div>
              <div className="app-stage">
                <div className="transcript-stage">
                  <StatusOverlay />
                  <PersonaKaraokeOverlay />
                  <TranscriptOverlay
                    participant="local"
                    size="md"
                    fadeInDuration={300}
                    fadeOutDuration={4000}
                  />
                </div>
              </div>
              <div className="app-control-bar">
                <ControlBar>
                  <UserAudioControl />
                  <UserVideoControl noVideo noDevicePicker />
                  <ConnectButton
                    onConnect={handleConnect}
                    onDisconnect={handleDisconnect}
                  />
                  <ControlBarDivider />
                  <SendTextInput />
                </ControlBar>
              </div>
            </main>
          </div>
          </AgentStateProvider>
        )}
      </PipecatAppBase>
    </FullScreenContainer>
  );
}
