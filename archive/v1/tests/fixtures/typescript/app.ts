import { formatText } from './utils';

export class Runner {
  execute(input: string): string {
    const cleaned = formatText(input);
    sharedOp(cleaned);
    externalTool(cleaned);
    return this.wrap(cleaned);
  }

  wrap(val: string): string {
    return val;
  }
}

export const startRunner = (input: string): string => {
  const runner = new Runner();
  return runner.execute(input);
};
