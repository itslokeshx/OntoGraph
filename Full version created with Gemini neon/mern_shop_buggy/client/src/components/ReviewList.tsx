import React from 'react';
export function ReviewList({ reviews }: { reviews: Array<{ id: string; text: string }> }) {
  return <ul>{reviews.map((r) => <li key={r.id}>{r.text}</li>)}</ul>;
}
