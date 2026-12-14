import { readFileSync } from 'node:fs';
import { beforeAll, describe, expect, it } from 'vitest';
import {
  briefWordsState, checkAudienceOther, checkBrief, checkTopic, keyboardRun, loadBriefWords, tokenKind,
} from './briefRules';

beforeAll(() => loadBriefWords());

// The same cases the server's rules are tested with (backend/tests/test_brief_rules.py).
const CASES = JSON.parse(readFileSync(
  new URL('../../../backend/tests/fixtures/brief_rules_cases.json', import.meta.url), 'utf-8',
)).cases;

describe('the shared brief cases', () => {
  it.each(CASES.map((c, i) => [`${i + 1}. ${c.why}: ${JSON.stringify(c.topic)}`, c]))('%s', (_, c) => {
    const found = Object.fromEntries(checkBrief(c).map((e) => [e.field, e.code]));
    expect(found).toEqual(c.errors);
  });
});

describe('the brief-validation fixes', () => {
  it.each(['a123$ zdfsew', 'asdf qwer', 'zxcvb nmlk', '123 456', '!!! ???'])('rejects %s', (topic) => {
    expect(checkTopic(topic)).not.toBeNull();
  });

  it.each(['Climate change in Pakistan', 'AI in healthcare', 'COVID-19 vaccines', 'Web 3.0 basics',
    'Pakistan ki maeeshat', '5G technology', 'Mrs Dalloway', 'Barack Obama', 'Quaid-e-Azam', 'Hunza valley',
    'Kubernetes Docker'])('accepts %s', (topic) => {
    expect(checkTopic(topic)).toBeNull();
  });

  it('tells words, technical terms, numbers and junk apart', () => {
    const kinds = ['e-commerce', 'COVID-19', 'C++', 'Web3', '3.0', '21st', 'a123$'].map(tokenKind);
    expect(kinds).toEqual(['word', 'technical', 'technical', 'technical', 'number', 'number', 'junk']);
  });

  it('refuses no recognised word only when a word also looks made up', () => {
    expect(checkTopic('Dalloway zdfsew')).toBe('topic_unrecognised');
    expect(checkTopic('Mrs Dalloway')).toBeNull(); // names: the AI decides
    expect(checkTopic('what is the of')).toBeNull();
  });
});

describe('the word lists', () => {
  it('are loaded on demand, once', async () => {
    expect(briefWordsState()).toBe('ready');
    await expect(loadBriefWords()).resolves.toBe(true);
  });
});

describe('each rule', () => {
  it('passes English and Roman Urdu topics', () => {
    for (const topic of ['How to give a good presentation', 'Mehngai aur aam aadmi', 'Zindagi mein waqt ki ahmiyat']) {
      expect(checkTopic(topic)).toBeNull();
    }
  });

  it('finds keyboard mashing, repeats and numbers-only topics', () => {
    expect(checkTopic('asdfgh')).toBe('topic_gibberish');
    expect(checkTopic('qwert yuiop')).toBe('topic_gibberish');
    expect(checkTopic('aaaaaa')).toBe('topic_repeats');
    expect(checkTopic('hahaha lol')).toBe('topic_repeats');
    expect(checkTopic('12345 67890')).toBe('topic_needs_words');
    expect(checkTopic('!!! ???')).toBe('topic_needs_words');
  });

  it('checks required and short topics after trimming', () => {
    expect(checkTopic('   ')).toBe('topic_required');
    expect(checkTopic('  Abc  ')).toBe('topic_too_short');
    expect(checkTopic('Hello')).toBe('topic_needs_words');
  });

  it('allows acronyms and one odd word among real ones', () => {
    expect(checkTopic('HTML and CSS basics')).toBeNull();
    expect(checkTopic('Mrs Dalloway by Virginia Woolf')).toBeNull();
    expect(checkTopic('History of the QWERTY keyboard')).toBeNull();
  });

  it('measures keyboard runs one way along a row', () => {
    expect(keyboardRun('asdf')).toEqual([0, 4]);
    expect(keyboardRun('fdsa')).toEqual([0, 4]);
    expect(keyboardRun('liberty')).toEqual([4, 1]);
    expect(keyboardRun('sdsd')).toEqual([0, 2]);
  });

  it('checks a custom audience only when the audience is Other', () => {
    expect(checkAudienceOther('other', '')).toBe('audience_other_required');
    expect(checkAudienceOther('other', 'HR')).toBe('audience_other_length');
    expect(checkAudienceOther('other', 'x'.repeat(101))).toBe('audience_other_length');
    expect(checkAudienceOther('other', 'asdf')).toBe('audience_other_invalid');
    expect(checkAudienceOther('other', 'Talaba aur asatiza')).toBeNull();
    expect(checkAudienceOther('panel', 'asdf')).toBeNull();
  });
});
