import { render,screen,fireEvent,cleanup } from '@testing-library/react';
import { afterEach,it,expect,vi } from 'vitest';
import FileFilters,{defaultFilters} from './FileFilters';
afterEach(cleanup);
it('uses checkboxes for orientation and quality and preserves other defaults',()=>{
 const changed=vi.fn();render(<FileFilters value={{...defaultFilters,enabled:true,qualities:['1080p']}} onChange={changed}/>);
 fireEvent.click(screen.getByLabelText('Landscape'));
 expect(changed).toHaveBeenLastCalledWith({...defaultFilters,enabled:true,qualities:['1080p'],orientations:['landscape']});
 fireEvent.click(screen.getByLabelText('4K'));
 expect(changed).toHaveBeenLastCalledWith({...defaultFilters,enabled:true,qualities:['1080p','4k']});
});
it('converts range inputs into bytes and seconds',()=>{
 const changed=vi.fn();render(<FileFilters value={{...defaultFilters,enabled:true}} onChange={changed}/>);
 fireEvent.change(screen.getByLabelText('Minimum size (MiB)'),{target:{value:'10'}});
 expect(changed).toHaveBeenLastCalledWith({...defaultFilters,enabled:true,min_size:10485760});
 fireEvent.change(screen.getByLabelText('Maximum duration (minutes)'),{target:{value:'5'}});
 expect(changed).toHaveBeenLastCalledWith({...defaultFilters,enabled:true,max_duration:300});
});
it('makes inspection fallback and unknown handling explicit',()=>{
 const changed=vi.fn();render(<FileFilters value={{...defaultFilters,enabled:true}} onChange={changed}/>);
 fireEvent.click(screen.getByLabelText('Check completed downloads before publishing'));
 expect(changed).toHaveBeenLastCalledWith({...defaultFilters,enabled:true,verify_after_download:true});
 fireEvent.click(screen.getByLabelText('Include files with unknown metadata'));
 expect(changed).toHaveBeenLastCalledWith({...defaultFilters,enabled:true,include_unknown:false});
});
