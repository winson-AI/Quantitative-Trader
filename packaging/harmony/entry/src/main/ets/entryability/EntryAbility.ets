import { UIAbility } from '@kit.AbilityKit';
import { window } from '@kit.ArkUI';

export default class EntryAbility extends UIAbility {
  onWindowStageCreate(stage: window.WindowStage): void {
    try {
      stage.loadContent('pages/Index').catch(() => {
        console.error('QuantFlow: unable to load application page');
      });
    } catch {
      console.error('QuantFlow: window unavailable');
    }
  }
}
