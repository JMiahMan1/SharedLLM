import { useState, useEffect, useCallback, useRef } from 'react';
import { Capacitor } from '@capacitor/core';
import { Haptics, ImpactStyle } from '@capacitor/haptics';

export interface VoiceState {
  isActive: boolean;
  isListening: boolean;
  isSpeaking: boolean;
  transcript: string;
  error: string | null;
}

export function useVoiceAssistant() {
  const [state, setState] = useState<VoiceState>({
    isActive: false,
    isListening: false,
    isSpeaking: false,
    transcript: '',
    error: null,
  });

  const recognitionRef = useRef<SpeechRecognition | null>(null);
  const audioContextRef = useRef<AudioContext | null>(null);
  const analyserRef = useRef<AnalyserNode | null>(null);
  const mediaStreamRef = useRef<MediaStream | null>(null);
  const audioRequestRef = useRef(0);
  const animationFrameRef = useRef<number>(0);
  const onVolumeChangeRef = useRef<((frequencies: number[]) => void) | null>(null);

  const startListening = useCallback(() => {
    if (!('webkitSpeechRecognition' in window) && !('SpeechRecognition' in window)) {
      setState((s) => ({ ...s, error: 'Speech recognition not supported' }));
      return;
    }

    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    const recognition = new SpeechRecognition();
    recognition.continuous = true;
    recognition.interimResults = true;
    recognition.lang = 'en-US';

    recognition.onstart = () => {
      setState((s) => ({ ...s, isListening: true, error: null }));
    };

    recognition.onresult = (event: SpeechRecognitionEvent) => {
      let transcript = '';
      for (let i = 0; i < event.results.length; i++) {
        transcript += event.results[i][0].transcript;
      }
      setState((s) => ({ ...s, transcript }));
    };

    recognition.onerror = (event: SpeechRecognitionErrorEvent) => {
      setState((s) => ({ ...s, isListening: false, error: event.error }));
    };

    recognition.onend = () => {
      setState((s) => ({ ...s, isListening: false }));
    };

    recognitionRef.current = recognition;
    recognition.start();
  }, []);

  const stopListening = useCallback(() => {
    recognitionRef.current?.stop();
    recognitionRef.current = null;
    setState((s) => ({ ...s, isListening: false }));
  }, []);

  const startAudioVisualization = useCallback(async (onVolumeChange: (frequencies: number[]) => void) => {
    const request = ++audioRequestRef.current;
    onVolumeChangeRef.current = onVolumeChange;

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (request !== audioRequestRef.current) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      mediaStreamRef.current = stream;
      const audioContext = new AudioContext();
      const analyser = audioContext.createAnalyser();
      const source = audioContext.createMediaStreamSource(stream);

      analyser.fftSize = 256;
      source.connect(analyser);

      audioContextRef.current = audioContext;
      analyserRef.current = analyser;

      const dataArray = new Uint8Array(analyser.frequencyBinCount);

      const analyze = () => {
        if (!analyserRef.current) return;
        analyserRef.current.getByteFrequencyData(dataArray);
        
        // Downsample frequency data to 32 bands
        const barCount = 32;
        const groupSize = Math.floor(dataArray.length / barCount) || 1;
        const frequencies: number[] = [];
        
        for (let i = 0; i < barCount; i++) {
          let sum = 0;
          const start = i * groupSize;
          for (let j = 0; j < groupSize; j++) {
            sum += dataArray[start + j] || 0;
          }
          const avg = sum / groupSize;
          // Scale to percentage (0 - 100)
          frequencies.push((avg / 255) * 100);
        }

        onVolumeChangeRef.current?.(frequencies);
        animationFrameRef.current = requestAnimationFrame(analyze);
      };
      analyze();
    } catch {
      if (request === audioRequestRef.current) {
        setState((s) => ({ ...s, error: 'Microphone access denied' }));
      }
    }
  }, []);

  const stopAudioVisualization = useCallback(() => {
    audioRequestRef.current += 1;
    cancelAnimationFrame(animationFrameRef.current);
    mediaStreamRef.current?.getTracks().forEach((track) => track.stop());
    mediaStreamRef.current = null;
    if (audioContextRef.current) {
      audioContextRef.current.close().catch(() => {});
      audioContextRef.current = null;
    }
    analyserRef.current = null;
  }, []);

  const activate = useCallback(() => {
    setState({ isActive: true, isListening: true, isSpeaking: false, transcript: '', error: null });
    if (Capacitor.isNativePlatform()) {
      Haptics.impact({ style: ImpactStyle.Medium });
    }
    startListening();
    startAudioVisualization(() => {});
  }, [startListening, startAudioVisualization]);

  const deactivate = useCallback(() => {
    stopListening();
    stopAudioVisualization();
    setState({ isActive: false, isListening: false, isSpeaking: false, transcript: '', error: null });
  }, [stopListening, stopAudioVisualization]);

  useEffect(() => {
    return () => {
      stopListening();
      stopAudioVisualization();
    };
  }, [stopListening, stopAudioVisualization]);

  return {
    state,
    activate,
    deactivate,
    startAudioVisualization,
    stopAudioVisualization,
  };
}
