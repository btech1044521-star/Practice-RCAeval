import IncidentIntake from '../incident/IncidentIntake';
import ScenarioGallery from './ScenarioGallery';

type Props = {
  symptom: string;
  onSymptomChange: (v: string) => void;
  onStartManual: (symptom: string) => void;
  onStartScenario: (scenarioId: string, title: string, story: string) => void;
  disabled: boolean;
};

export default function ScenarioIntake({
  symptom,
  onSymptomChange,
  onStartManual,
  onStartScenario,
  disabled,
}: Props) {
  return (
    <div className="flex flex-col gap-4">
      <IncidentIntake
        symptom={symptom}
        onSymptomChange={onSymptomChange}
        onStart={(_, s) => onStartManual(s)}
        disabled={disabled}
        hideScenarios
      />
      <div className="glass-panel p-5">
        <ScenarioGallery
          onRun={onStartScenario}
          disabled={disabled}
        />
      </div>
    </div>
  );
}
