import { forbidden } from '../services/ui/src/lib/writingHelp/useAutoCorrect';

const input = document.createElement('input');
console.log('input element:', input);
console.log('input tagName:', input.tagName);
console.log('FORBIDDEN_TAGS includes input.tagName:', (['INPUT', 'TEXTAREA', 'SELECT'] as const).includes(input.tagName));

const div = document.createElement('div');
console.log('div element:', div);
console.log('div tagName:', div.tagName);
console.log('FORBIDDEN_TAGS includes div.tagName:', (['INPUT', 'TEXTAREA', 'SELECT'] as const).includes(div.tagName));