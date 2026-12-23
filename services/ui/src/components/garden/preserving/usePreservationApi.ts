import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useRef, useEffect } from 'react';
import { api } from '../../services/api';
import type {
  CanningAltitudeAdjustedIn,
  CanningAltitudeAdjustedResult,
  CanningRuleOfThumbIn,
  CanningRuleOfThumbResult,
  CanningAcidificationIn,
  CanningAcidificationResult,
  CanningChecklistIn,
  CanningChecklistResult,
  TinctureRatioIn,
  TinctureRatioResult,
  OxymelRatioIn,
  OxymelRatioResult,
  GlyceriteRatioIn,
  GlyceriteRatioResult,
  InfusedOilRatioIn,
  InfusedOilRatioResult,
  SalveRatioIn,
  SalveRatioResult,
  MacerationCountdownIn,
  MacerationCountdownResult,
  BrineCalculatorIn,
  BrineCalculatorResult,
  DehydrationGuideIn,
  DehydrationGuideResult,
} from '../../types/api';

type ApiError = { response?: { data?: { detail?: string } } };

function getErrorMessage(err: ApiError): string {
  return err?.response?.data?.detail || 'Failed to calculate';
}

/** Shared hook for all preservation API calls with debounced execution. */
export function usePreservationApi() {
  const queryClient = useQueryClient();
  const abortRef = useRef<AbortController | null>(null);
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Cancel any in-flight request
  const cancel = useCallback(() => {
    if (abortRef.current) {
      abortRef.current.abort();
      abortRef.current = null;
    }
    if (debounceRef.current) {
      clearTimeout(debounceRef.current);
      debounceRef.current = null;
    }
  }, []);

  useEffect(() => () => cancel(), [cancel]);

  const canningAltitudeAdjusted = useMutation({
    mutationFn: (body: CanningAltitudeAdjustedIn) =>
      api.gardenCanningAltitudeAdjusted(body),
    onError: () => cancel(),
  });

  const canningRuleOfThumb = useMutation({
    mutationFn: (body: CanningRuleOfThumbIn) =>
      api.gardenCanningRuleOfThumb(body),
    onError: () => cancel(),
  });

  const canningAcidification = useMutation({
    mutationFn: (body: CanningAcidificationIn) =>
      api.gardenCanningAcidification(body),
    onError: () => cancel(),
  });

  const canningChecklist = useMutation({
    mutationFn: (body: CanningChecklistIn) =>
      api.gardenCanningChecklist(body),
    onError: () => cancel(),
  });

  const tinctureRatio = useMutation({
    mutationFn: (body: TinctureRatioIn) =>
      api.gardenTinctureRatio(body),
    onError: () => cancel(),
  });

  const oxymelRatio = useMutation({
    mutationFn: (body: OxymelRatioIn) =>
      api.gardenOxymelRatio(body),
    onError: () => cancel(),
  });

  const glyceriteRatio = useMutation({
    mutationFn: (body: GlyceriteRatioIn) =>
      api.gardenGlyceriteRatio(body),
    onError: () => cancel(),
  });

  const infusedOilRatio = useMutation({
    mutationFn: (body: InfusedOilRatioIn) =>
      api.gardenInfusedOilRatio(body),
    onError: () => cancel(),
  });

  const salveRatio = useMutation({
    mutationFn: (body: SalveRatioIn) =>
      api.gardenSalveRatio(body),
    onError: () => cancel(),
  });

  const macerationCountdown = useMutation({
    mutationFn: (body: MacerationCountdownIn) =>
      api.gardenMacerationCountdown(body),
    onError: () => cancel(),
  });

  const brineCalculator = useMutation({
    mutationFn: (body: BrineCalculatorIn) =>
      api.gardenBrineCalculator(body),
    onError: () => cancel(),
  });

  const dehydrationGuide = useMutation({
    mutationFn: (body: DehydrationGuideIn) =>
      api.gardenDehydrationGuide(body),
    onError: () => cancel(),
  });

  /** Debounced mutation executor — prevents stale results from showing for new inputs. */
  const executeDebounced = useCallback(
    <T,>(
      mutation: ReturnType<typeof useMutation<T, unknown, unknown, unknown>>,
      variables: unknown,
      delayMs = 300
    ): Promise<T | null> => {
      return new Promise((resolve) => {
        if (debounceRef.current) {
          clearTimeout(debounceRef.current);
        }
        debounceRef.current = setTimeout(() => {
          mutation.mutate(variables as never, {
            onSuccess: (data) => resolve(data as T),
            onError: () => resolve(null),
          });
        }, delayMs);
      });
    },
    []
  );

  const isAnyPending =
    canningAltitudeAdjusted.isPending ||
    canningRuleOfThumb.isPending ||
    canningAcidification.isPending ||
    canningChecklist.isPending ||
    tinctureRatio.isPending ||
    oxymelRatio.isPending ||
    glyceriteRatio.isPending ||
    infusedOilRatio.isPending ||
    salveRatio.isPending ||
    macerationCountdown.isPending ||
    brineCalculator.isPending ||
    dehydrationGuide.isPending;

  return {
    // Mutations
    canningAltitudeAdjusted,
    canningRuleOfThumb,
    canningAcidification,
    canningChecklist,
    tinctureRatio,
    oxymelRatio,
    glyceriteRatio,
    infusedOilRatio,
    salveRatio,
    macerationCountdown,
    brineCalculator,
    dehydrationGuide,
    // Helpers
    executeDebounced,
    cancel,
    isAnyPending,
    getErrorMessage,
  };
}