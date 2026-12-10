import { render,screen,fireEvent,waitFor,cleanup } from '@testing-library/react';
import { afterEach,beforeEach,it,expect,vi } from 'vitest';
import DownloadForm from './DownloadForm';
import { api } from '../services/api';
vi.mock('../services/api',()=>({api:vi.fn()}));
beforeEach(()=>{HTMLDialogElement.prototype.showModal=vi.fn(function(this:HTMLDialogElement){this.setAttribute('open','');});});
afterEach(()=>{cleanup();vi.resetAllMocks();});
const destination={id:'pictures',name:'Pictures',path:'/downloads/pictures',description:'',icon:'folder',is_default:true,organisation:'inherit',accessible:true,writable:true} as const;
function form(){const created=vi.fn();render(<DownloadForm destinations={[destination]} onCreated={created} onManage={vi.fn()}/>);fireEvent.change(screen.getByLabelText('What caught your eye?'),{target:{value:'https://example.com/gallery'}});return created;}
it.each([['Prefix','start'],['Suffix','end']])('sends a %s tag through the existing filename API',async(_,position)=>{
 vi.mocked(api).mockResolvedValue({single_file:true});const created=form();
 fireEvent.change(screen.getByLabelText(/Tag \(optional\)/),{target:{value:'  Nature  '}});
 fireEvent.change(screen.getByLabelText('Position'),{target:{value:position}});
 fireEvent.click(screen.getByRole('button',{name:'Pluck'}));
 await waitFor(()=>expect(created).toHaveBeenCalledOnce());
 expect(api).toHaveBeenCalledWith('/downloads','POST',{url:'https://example.com/gallery',destination_id:'pictures',custom_fields:{tag:'Nature'},filename_position:position});
 expect(screen.getByLabelText(/Tag \(optional\)/)).toHaveValue('');
 expect(screen.getByLabelText('What caught your eye?')).toHaveValue('');
 expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
 expect(screen.getByLabelText('Position')).toHaveValue(position);
});
it('keeps an empty tag optional and supports Enter submission',async()=>{
 vi.mocked(api).mockResolvedValue({single_file:true});const created=form();
 fireEvent.change(screen.getByLabelText(/Tag \(optional\)/),{target:{value:'   '}});
 fireEvent.submit(screen.getByRole('button',{name:'Pluck'}).closest('form')!);
 await waitFor(()=>expect(created).toHaveBeenCalledOnce());
 expect(api).toHaveBeenCalledWith('/downloads','POST',{url:'https://example.com/gallery',destination_id:'pictures'});
});
it('retains the tag and position if queue submission fails',async()=>{
 vi.mocked(api).mockResolvedValueOnce({single_file:true}).mockRejectedValueOnce(new Error('Queue full'));form();
 fireEvent.change(screen.getByLabelText(/Tag \(optional\)/),{target:{value:'Keep me'}});
 fireEvent.change(screen.getByLabelText('Position'),{target:{value:'end'}});
 fireEvent.click(screen.getByRole('button',{name:'Pluck'}));
 expect(await screen.findByRole('alert')).toHaveTextContent('Queue full');
 expect(screen.getByLabelText(/Tag \(optional\)/)).toHaveValue('Keep me');
 expect(screen.getByLabelText('Position')).toHaveValue('end');
});
it('submits a masked link password and clears it after acceptance',async()=>{
 vi.mocked(api).mockResolvedValue({single_file:true});const created=form();
 fireEvent.click(screen.getByRole('button',{name:'Download password'}));
 const input=screen.getByLabelText('Download password (optional)');
 expect(input).toHaveAttribute('type','password');
 fireEvent.change(input,{target:{value:'  secret  '}});
 fireEvent.click(screen.getByRole('button',{name:'Pluck'}));
 await waitFor(()=>expect(created).toHaveBeenCalledOnce());
 expect(api).toHaveBeenCalledWith('/downloads','POST',{url:'https://example.com/gallery',destination_id:'pictures',password:'  secret  '});
 fireEvent.click(screen.getByRole('button',{name:'Download password'}));
 expect(screen.getByLabelText('Download password (optional)')).toHaveValue('');
});

it('lets users pick album files and keeps destination, tags and password',async()=>{
 vi.mocked(api).mockResolvedValueOnce({preview_id:'preview',title:'Album',files:[{id:'one',name:'one.jpg',size:5,available:true},{id:'two',name:'two.mp4',size:10,available:true},{id:'blocked',name:'blocked.zip',size:null,available:false}]}).mockResolvedValueOnce({});
 const created=form();
 fireEvent.change(screen.getByLabelText(/Tag \(optional\)/),{target:{value:'Nature'}});
 fireEvent.click(screen.getByRole('button',{name:'Download password'}));
 fireEvent.change(screen.getByLabelText('Download password (optional)'),{target:{value:'secret'}});
 fireEvent.click(screen.getByRole('button',{name:'Pluck'}));
 await screen.findByRole('dialog',{name:'Choose files to download'});
 const checkbox=await screen.findByRole('checkbox',{name:/one.jpg/});
 expect(screen.getByRole('checkbox',{name:/blocked.zip/})).toBeDisabled();
 expect(screen.getByRole('button',{name:'Select all'})).toHaveAttribute('title','Select all');
 expect(screen.getByRole('button',{name:'Select all'}).textContent).toBe('');
 expect(screen.getByRole('button',{name:'Select none'}).textContent).toBe('');
 fireEvent.click(screen.getByRole('button',{name:'Select none'}));
 expect(screen.getByRole('button',{name:'Download selected (0)'})).toBeDisabled();
 fireEvent.click(screen.getByRole('button',{name:'Select all'}));
 expect(checkbox).toBeChecked();
 expect(screen.getByRole('checkbox',{name:/two.mp4/})).toBeChecked();
 expect(screen.getByRole('checkbox',{name:/blocked.zip/})).not.toBeChecked();
 fireEvent.click(checkbox);
 fireEvent.click(screen.getByRole('button',{name:'Download selected (1)'}));
 await waitFor(()=>expect(created).toHaveBeenCalledOnce());
 expect(api).toHaveBeenLastCalledWith('/downloads','POST',{url:'https://example.com/gallery',destination_id:'pictures',password:'secret',custom_fields:{tag:'Nature'},filename_position:'start',preview_id:'preview',selected_files:['two']});
});
it('does not silently enqueue all files when listing fails',async()=>{
 vi.mocked(api).mockRejectedValue(new Error('Listing failed'));const created=form();
 fireEvent.click(screen.getByRole('button',{name:'Pluck'}));
 await screen.findByRole('alert');
 expect(created).not.toHaveBeenCalled();
 expect(api).toHaveBeenCalledTimes(1);
 fireEvent.click(screen.getByRole('button',{name:'Cancel'}));
 expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
 expect(screen.getByLabelText('What caught your eye?')).toHaveValue('https://example.com/gallery');
});
it('ignores an album response received after cancellation',async()=>{
 let resolve!:(value:unknown)=>void;
 vi.mocked(api).mockImplementationOnce(()=>new Promise(r=>{resolve=r;}));const created=form();
 fireEvent.click(screen.getByRole('button',{name:'Pluck'}));
 await screen.findByRole('status');
 expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
 fireEvent.click(screen.getByRole('button',{name:'Cancel'}));
 resolve({single_file:true});
 await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
 expect(created).not.toHaveBeenCalled();expect(api).toHaveBeenCalledTimes(1);
});
it('sends per-download filter checkboxes to both preview and queue',async()=>{
 vi.mocked(api).mockResolvedValue({single_file:true});const created=form();
 fireEvent.click(screen.getByLabelText('Filter files'));
 fireEvent.click(screen.getByLabelText('Landscape'));
 fireEvent.click(screen.getByRole('button',{name:'Pluck'}));
 await waitFor(()=>expect(created).toHaveBeenCalledOnce());
 expect(api).toHaveBeenCalledWith('/downloads/preview','POST',expect.objectContaining({file_filters:expect.objectContaining({enabled:true,orientations:['landscape']})}));
 expect(api).toHaveBeenLastCalledWith('/downloads','POST',expect.objectContaining({file_filters:expect.objectContaining({enabled:true,orientations:['landscape']})}));
});
