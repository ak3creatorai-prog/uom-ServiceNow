(() => {
  const assessmentError = document.getElementById('assessment-error');
  if (assessmentError) assessmentError.focus();
  const category=document.getElementById('categoryId'), sub=document.getElementById('subcategoryId');
  if(category && sub){
    const refresh=()=>{ for(const option of sub.options){ if(!option.value) continue; option.hidden=option.disabled=option.dataset.category!==category.value; if(option.selected&&option.disabled) sub.value=''; }};
    category.addEventListener('change',refresh); refresh();
  }
  const technical=document.getElementById('technicalRisk'), impact=document.getElementById('businessImpact'), out=document.getElementById('risk-preview');
  if(technical && impact && out){
    const levels=['LOW','MEDIUM','HIGH'], risk=['Low','Low','Medium','High','Critical'];
    const refresh=()=>{out.textContent=technical.value&&impact.value?risk[levels.indexOf(technical.value)+levels.indexOf(impact.value)]:'Not assessed'; };
    technical.addEventListener('change',refresh); impact.addEventListener('change',refresh); refresh();
  }
})();
