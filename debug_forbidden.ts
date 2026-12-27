import { forbidden } from '../services/ui/src/lib/writingHelp/useAutoCorrect';

const input = document.createElement('input');
console.log('input tagName:', input.tagName);
console.log('forbidden(input):', forbidden(input));

const div = document.createElement('div');
console.log('div tagName:', div.tagName);
console.log('forbidden(div):', forbidden(div));