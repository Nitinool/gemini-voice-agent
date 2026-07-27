/**
 * voice-agent-demo 前端 — 单角色（豆包）
 * Plasma 固定金色配色，左侧 sidebar 会话列表 + 消息历史 + settings.
 */
import '@pipecat-ai/voice-ui-kit/styles';

import { useMemo, useRef } from 'react';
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
import { Plasma, type PlasmaConfig, type PlasmaRef } from '@pipecat-ai/voice-ui-kit/webgl';

import { PLASMA_COLORS } from './config';
import { HistorySidebar } from './HistorySidebar';
import { HistoryReplayInjector } from './HistoryReplayInjector';
import { SessionActivator } from './SessionActivator';
import { SendTextInput } from './SendTextInput';
import { StatusOverlay } from './StatusOverlay';
import { CameraPreview } from './CameraPreview';
import { PersonaKaraokeOverlay } from './PersonaKaraokeOverlay';

/** Plasma 全屏背景层（固定金色配色）.*/
function PlasmaBackground() {
  const plasmaRef = useRef<PlasmaRef | null>(null);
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
      ref={plasmaRef}
      className="app-plasma"
      initialConfig={initialConfig}
      fallbackContent={<div className="app-plasma-fallback" />}
    />
  );
}

export default function App() {
  return (
    <FullScreenContainer>
      <PipecatAppBase
        transportType="smallwebrtc"
        connectParams={{ webrtcUrl: '/api/offer' }}
        clientOptions={{ enableMic: true, enableCam: true }}
        connectOnMount
      >
        {({ handleConnect, handleDisconnect }: PipecatBaseChildProps) => (
          <div className="app-shell">
            <HistoryReplayInjector />
            <SessionActivator />
            <HistorySidebar />
            <main className="app-main">
              <PlasmaBackground />
              <div className="top-bar">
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
                <CameraPreview />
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
        )}
      </PipecatAppBase>
    </FullScreenContainer>
  );
}
