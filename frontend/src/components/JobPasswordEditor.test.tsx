import { render,screen,fireEvent,waitFor,cleanup } from '@testing-library/react';
import { afterEach,it,expect,vi } from 'vitest';
import JobPasswordEditor from './JobPasswordEditor';
import { api, Job } from '../services/api';
vi.mock('../services/api',()=>({api:vi.fn()}));
afterEach(()=>{cleanup();vi.resetAllMocks();});
HTMLDialogElement.prototype.showModal=function(){this.setAttribute('open','');};
const job={id:'job',has_password:true,status:'failed'} as Job;
it('replaces a saved password without reading or prefilling it',async()=>{
 vi.mocked(api).mockResolvedValue({has_password:true});const saved=vi.fn(),close=vi.fn();
 render(<JobPasswordEditor job={job} onSaved={saved} onClose={close}/>);
 const input=screen.getByLabelText('Replace password');expect(input).toHaveValue('');expect(input).toHaveAttribute('type','password');
 fireEvent.change(input,{target:{value:'replacement'}});fireEvent.click(screen.getByRole('button',{name:'Save password'}));
 await waitFor(()=>expect(close).toHaveBeenCalledOnce());
 expect(saved).toHaveBeenCalledOnce();expect(api).toHaveBeenCalledWith('/downloads/job/password','PATCH',{password:'replacement'});
});
it('can remove a saved password without entering it',async()=>{
 vi.mocked(api).mockResolvedValue({has_password:false});const close=vi.fn();
 render(<JobPasswordEditor job={job} onSaved={vi.fn()} onClose={close}/>);
 fireEvent.click(screen.getByRole('button',{name:'Remove saved password'}));
 await waitFor(()=>expect(close).toHaveBeenCalledOnce());
 expect(api).toHaveBeenCalledWith('/downloads/job/password','PATCH',{password:null});
});
