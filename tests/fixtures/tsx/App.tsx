import { formatLabel } from './format';

export const Card = ({ title }: { title: string }) => {
  const text = formatLabel(title);
  sharedBadge(text);
  externalRender(text);
  return <div>{renderTitle(text)}</div>;
};

function renderTitle(text: string): string {
  return text;
}
