import {unique} from './view.js';

// The service owns saved text. Session storage covers reloads between a keystroke
// and the service receipt. Keep each pending save bound to its original version.
const storageKey = id => 'draft-' + id;
const sameContent = (a,b) => a.text===b.text && a.choice?.task===b.choice?.task &&
  a.choice?.revision===b.choice?.revision && a.choice?.choiceMessage===b.choice?.choiceMessage;
export class Draft {
  constructor(id, saved, changed) {
    this.id = id;
    this.changed = changed;
    this.saved = saved;
    this.text = saved.text;
    this.choice = saved.choice;
    this.seq = 0;
    const pending = sessionStorage.getItem(storageKey(id));
    if (pending) {
      const local = JSON.parse(pending);
      this.text = local.text;
      this.choice = local.choice;
      this.request = local.request;
      if (local.version !== saved.version && !this.request && !sameContent(this,saved)) this.conflict = saved;
    }
  }
  get dirty() {
    // Even identical words are a new draft when typed after submission.
    return !!this.request || !sameContent(this,this.saved) ||
      (this.sentVersion === this.saved.version && this.seq !== this.sentEdit);
  }
  markSubmitted() {
    this.sentEdit = this.seq;
    this.sentVersion = this.saved.version;
    return this.sentVersion;
  }
  remember() {
    try {
      if (this.dirty) sessionStorage.setItem(storageKey(this.id), JSON.stringify({
        text:this.text, choice:this.choice, version:this.saved.version, request:this.request
      }));
      else sessionStorage.removeItem(storageKey(this.id));
    } catch {
      this.noBackup = true;
    }
  }
  edit(text,choice) {
    this.seq++;
    this.choice = choice;
    this.text = text;
    this.remember();
    this.changed();
    clearTimeout(this.timer);
    this.timer = setTimeout(()=>this.flush().catch(()=>{}), 300);
  }
  observe(saved) {
    if (this.saving || saved.version <= this.saved.version) return;
    if (this.dirty && !sameContent(this,saved)) {
      if (!this.justCleared(saved)) {
        this.conflict = saved;
        this.error = '有另一版草稿，请核对后保存。';
        return;
      }
    } else {
      this.text = saved.text;
      this.choice = saved.choice;
      this.request = null;
    }
    this.saved = saved;
    this.remember();
  }
  justCleared(saved) {
    return saved.text === '' && this.sentVersion === this.saved.version && saved.version === this.saved.version + 1;
  }
  resolve(keepMine) {
    this.saved = this.conflict;
    this.conflict = this.error = this.request = null;
    const draft=keepMine ? this : this.saved;
    this.edit(draft.text,draft.choice);
  }
  async saveOne() {
    const request = this.request ||= unique('draft',this.id,{
      text:this.text,version:this.saved.version,choice:this.choice
    });
    this.remember();
    try {
      this.saved = await api.action(request);
      this.request = null;
      if (request.args.choice && !sameContent(this.saved,request.args)) {
        throw new Error('这次选择未保存，请重新选取。');
      }
    } catch (error) {
      if (error.code !== 'offline') this.request = null;
      if (error.code !== 'stale_draft') throw error;
      const {draft} = await api.action({op:'state',thread:this.id});
      // An accepted ask clears only the exact input version that was sent.
      if (sameContent(this,draft) || this.justCleared(draft)) this.saved = draft;
      else {
        this.conflict = draft;
        throw error;
      }
    } finally {
      this.remember();
    }
  }
  async flush() {
    clearTimeout(this.timer);
    if (this.conflict) throw new Error('有另一版草稿，请核对后保存。');
    if (this.saving) return this.saving;
    this.error = null;
    this.saving = (async()=>{
      while (this.dirty) await this.saveOne();
    })();
    this.changed();
    try {
      await this.saving;
    } catch (error) {
      this.error = error.message;
      throw error;
    } finally {
      this.saving = null;
      this.changed();
    }
  }
}
