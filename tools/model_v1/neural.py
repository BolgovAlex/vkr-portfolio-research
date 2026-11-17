"""Small full-batch MLP with explicit train-only numerical convergence checks.

This module never loads data or starts training on import. Predictors must be
transformed by the common past-only preprocessing before calling fit_mlp.
"""
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
import json
import numpy as np
from scipy.optimize import minimize


DEFAULT_CONFIG={
    'hidden_units':8,'l2':0.01,'adam_steps':300,'adam_learning_rate':0.003,
    'adam_beta1':0.9,'adam_beta2':0.999,'adam_epsilon':1e-8,
    'lbfgs_maxiter':3000,'lbfgs_maxfun':6000,'lbfgs_gtol':1e-5,
    'lbfgs_ftol':1e-14,'lbfgs_maxls':50,
    'bfgs_maxiter':1500,'bfgs_maxfun':6000,'bfgs_gtol':1e-5,
    'certificate_gradient_inf':1e-4,'history_every':10,
}


def unpack(theta,n_features,hidden):
    end=n_features*hidden
    w1=theta[:end].reshape(n_features,hidden)
    b1=theta[end:end+hidden]
    w2=theta[end+hidden:end+2*hidden]
    b2=theta[end+2*hidden]
    return w1,b1,w2,b2


def predict_standardized(theta,x,hidden):
    w1,b1,w2,b2=unpack(theta,x.shape[1],hidden)
    return np.tanh(x@w1+b1)@w2+b2


def loss_gradient(theta,x,y,weights,hidden,l2):
    """Half weighted MSE plus half l2 times squared weights; biases unpenalized."""
    w1,b1,w2,b2=unpack(theta,x.shape[1],hidden)
    activations=np.tanh(x@w1+b1)
    residual=activations@w2+b2-y
    weighted=residual*weights
    loss=0.5*np.dot(weights,residual*residual)+0.5*l2*(np.sum(w1*w1)+np.dot(w2,w2))
    grad_w2=activations.T@weighted+l2*w2
    grad_b2=np.sum(weighted)
    back=weighted[:,None]*w2[None,:]*(1-activations*activations)
    grad_w1=x.T@back+l2*w1
    grad_b1=np.sum(back,axis=0)
    gradient=np.concatenate([grad_w1.ravel(),grad_b1,grad_w2,np.array([grad_b2])])
    return float(loss),gradient


@dataclass
class NumpyMLP:
    theta:np.ndarray
    n_features:int
    hidden_units:int
    target_mean:float
    target_scale:float

    def predict(self,x):
        x=np.asarray(x,dtype=np.float64)
        if x.ndim!=2 or x.shape[1]!=self.n_features or not np.isfinite(x).all():
            raise ValueError('Invalid transformed predictor matrix')
        return predict_standardized(self.theta,x,self.hidden_units)*self.target_scale+self.target_mean

    def save(self,path,adam_theta=None):
        payload={'theta':self.theta,'n_features':np.array(self.n_features),'hidden_units':np.array(self.hidden_units),
                 'target_mean':np.array(self.target_mean),'target_scale':np.array(self.target_scale)}
        if adam_theta is not None:payload['adam_theta']=adam_theta
        np.savez_compressed(Path(path),**payload)

    @classmethod
    def load(cls,path):
        with np.load(path,allow_pickle=False) as d:
            return cls(d['theta'],int(d['n_features']),int(d['hidden_units']),float(d['target_mean']),float(d['target_scale']))


class EvaluationBudgetExceeded(RuntimeError):pass


def fit_mlp(x,y,seed,config=None,sample_weight=None,validation=None,progress=None):
    """Fit a fixed objective, Adam then predefined train-gradient polishing.

    validation is an optional (X,y[,weights]) tuple, strictly for monitoring. Its values
    never determine stopping, optimizer configuration or returned checkpoint.
    Temporal split and fit cutoffs are enforced by the caller/common runner.
    """
    cfg={**DEFAULT_CONFIG,**(config or {})}
    x=np.ascontiguousarray(x,dtype=np.float64);y=np.asarray(y,dtype=np.float64)
    if x.ndim!=2 or y.shape!=(len(x),) or not np.isfinite(x).all() or not np.isfinite(y).all():
        raise ValueError('MLP expects finite, equally indexed transformed X/y')
    if len(x)<2:raise ValueError('MLP requires at least two training observations')
    weights=np.ones(len(y)) if sample_weight is None else np.asarray(sample_weight,dtype=np.float64)
    if weights.shape!=y.shape or not np.isfinite(weights).all() or (weights<=0).any():raise ValueError('Invalid sample weights')
    weights=weights/weights.sum()
    target_mean=float(np.dot(weights,y));target_scale=float(np.sqrt(np.dot(weights,(y-target_mean)**2)))
    if not np.isfinite(target_scale) or target_scale<1e-12:target_scale=1.0
    standardized=(y-target_mean)/target_scale
    p=x.shape[1];hidden=int(cfg['hidden_units']);rng=np.random.default_rng(seed)
    theta=np.concatenate([rng.normal(0,np.sqrt(2/(p+hidden)),size=p*hidden),np.zeros(hidden),
                          rng.normal(0,np.sqrt(2/(hidden+1)),size=hidden),np.zeros(1)])
    if validation is not None:
        vx,vy=validation[:2];vx=np.ascontiguousarray(vx,dtype=np.float64);vy=np.asarray(vy,dtype=np.float64)
        if vx.shape[1]!=p or len(vx)!=len(vy) or not np.isfinite(vx).all() or not np.isfinite(vy).all():raise ValueError('Invalid chronological validation arrays')
        validation_weights=np.ones(len(vy)) if len(validation)==2 else np.asarray(validation[2],dtype=np.float64)
        if validation_weights.shape!=vy.shape or not np.isfinite(validation_weights).all() or (validation_weights<=0).any():raise ValueError('Invalid validation weights')
        validation_weights=validation_weights/validation_weights.sum()
    started=perf_counter();history=[];trace=[];phase_reports=[];cache={};all_function_evaluations=0

    def evaluate(t):
        nonlocal all_function_evaluations
        if 'theta' not in cache or not np.array_equal(cache['theta'],t):
            value,gradient=loss_gradient(t,x,standardized,weights,hidden,float(cfg['l2']))
            if not np.isfinite(value) or not np.isfinite(gradient).all():raise FloatingPointError('Non-finite MLP objective or gradient')
            cache.update(theta=t.copy(),value=value,gradient=gradient);all_function_evaluations+=1
        return cache['value'],cache['gradient']

    def record(t,phase,iteration,detailed=True):
        value,g=evaluate(t)
        row={'phase':phase,'iteration':int(iteration),'objective':float(value),'gradient_inf':float(np.max(np.abs(g))),
             'elapsed_seconds':float(perf_counter()-started)}
        trace.append(row)
        if detailed:
            prediction=predict_standardized(t,x,hidden)*target_scale+target_mean
            row={**row,'train_mse_raw':float(np.dot(weights,(prediction-y)**2)),
                 'prediction_std_raw':float(np.std(prediction)),'validation_mse_raw':None}
            if validation is not None:
                vp=predict_standardized(t,vx,hidden)*target_scale+target_mean
                row['validation_mse_raw']=float(np.dot(validation_weights,(vp-vy)**2))
            history.append(row)
            if progress is not None:progress(row)
        return value,g

    record(theta,'initial',0)
    m=np.zeros_like(theta);v=np.zeros_like(theta)
    for step in range(1,int(cfg['adam_steps'])+1):
        _,g=evaluate(theta)
        b1=float(cfg['adam_beta1']);b2=float(cfg['adam_beta2'])
        m=b1*m+(1-b1)*g;v=b2*v+(1-b2)*g*g
        theta=theta-float(cfg['adam_learning_rate'])*(m/(1-b1**step))/(np.sqrt(v/(1-b2**step))+float(cfg['adam_epsilon']))
        record(theta,'adam',step,step%int(cfg['history_every'])==0 or step==int(cfg['adam_steps']))
    adam_theta=theta.copy();adam_objective,adam_gradient=evaluate(theta)
    phase_reports.append({'phase':'adam','steps':int(cfg['adam_steps']),'objective':float(adam_objective),
                          'gradient_inf':float(np.max(np.abs(adam_gradient))),'stopped_by':'fixed_prefit_step_budget'})

    def polish(method,options,maxfun):
        nonlocal theta
        counter=0;fun_calls=0;accepted=theta.copy()
        def objective(t):
            nonlocal fun_calls
            fun_calls+=1
            if fun_calls>maxfun:raise EvaluationBudgetExceeded(method+' evaluation budget')
            return evaluate(t)
        def callback(t):
            nonlocal counter,accepted
            counter+=1;accepted=t.copy()
            record(t,method,counter,counter%int(cfg['history_every'])==0)
        try:
            result=minimize(objective,theta,method=method,jac=True,callback=callback,options=options)
            theta=np.asarray(result.x,dtype=np.float64)
            value,g=record(theta,method,int(result.nit))
            report={'phase':method,'success':bool(result.success),'status':int(result.status),'message':str(result.message),
                    'iterations':int(result.nit),'function_calls':int(result.nfev),'objective':value,'gradient_inf':float(np.max(np.abs(g)))}
        except EvaluationBudgetExceeded as error:
            theta=accepted;value,g=record(theta,method,counter)
            report={'phase':method,'success':False,'status':'evaluation_budget_exhausted','message':str(error),
                    'iterations':counter,'function_calls':fun_calls-1,'objective':value,'gradient_inf':float(np.max(np.abs(g)))}
        phase_reports.append(report)
        return report

    lbfgs=polish('L-BFGS-B',{'maxiter':int(cfg['lbfgs_maxiter']),'maxfun':int(cfg['lbfgs_maxfun']),
                 'gtol':float(cfg['lbfgs_gtol']),'ftol':float(cfg['lbfgs_ftol']),'maxls':int(cfg['lbfgs_maxls'])},int(cfg['lbfgs_maxfun']))
    if not lbfgs['success'] or lbfgs['gradient_inf']>float(cfg['certificate_gradient_inf']):
        polish('BFGS',{'maxiter':int(cfg['bfgs_maxiter']),'gtol':float(cfg['bfgs_gtol']),'norm':np.inf},int(cfg['bfgs_maxfun']))
    value,g=record(theta,'final',0)
    gradient_inf=float(np.max(np.abs(g)));last=phase_reports[-1]
    final_prediction=predict_standardized(theta,x,hidden)*target_scale+target_mean
    loss_tail=[r['objective'] for r in trace if r['phase'] in ('L-BFGS-B','BFGS')]
    tail_change=abs(loss_tail[-1]-loss_tail[-11])/max(1.0,abs(loss_tail[-11])) if len(loss_tail)>=11 else None
    report={'config':cfg,'seed':int(seed),'train_rows':len(y),'n_features':p,'parameter_count':len(theta),
      'target_mean_train_only':target_mean,'target_scale_train_only':target_scale,
      'convergence_certified':bool(last['success'] and np.isfinite(theta).all() and gradient_inf<=float(cfg['certificate_gradient_inf'])),
      'optimizer_success':bool(last['success']),'gradient_inf':gradient_inf,'gradient_tolerance':float(cfg['certificate_gradient_inf']),
      'objective':float(value),'relative_loss_change_last10_accepted_steps':tail_change,
      'train_mse_raw':float(np.dot(weights,(final_prediction-y)**2)),'train_prediction_std_raw':float(np.std(final_prediction)),
      'function_evaluations_including_monitoring':all_function_evaluations,'elapsed_seconds':float(perf_counter()-started),
      'validation_used_for_selection':False,'phases':phase_reports,'history':history,'accepted_iteration_trace':trace}
    model=NumpyMLP(theta,p,hidden,target_mean,target_scale)
    return model,report,adam_theta


def gradient_check(seed=20261117):
    """Finite differences at fixed random parameters. No optimizer or fit is run."""
    rng=np.random.default_rng(seed);p=4;h=3;x=rng.normal(size=(13,p));y=rng.normal(size=13)
    weights=np.arange(1,14,dtype=float);weights/=weights.sum();theta=rng.normal(0,0.2,size=p*h+2*h+1)
    _,analytic=loss_gradient(theta,x,y,weights,h,0.01);epsilon=1e-6;numeric=np.zeros_like(theta)
    for i in range(len(theta)):
        step=np.zeros_like(theta);step[i]=epsilon
        numeric[i]=(loss_gradient(theta+step,x,y,weights,h,0.01)[0]-loss_gradient(theta-step,x,y,weights,h,0.01)[0])/(2*epsilon)
    maximum=float(np.max(np.abs(numeric-analytic)))
    return {'status':'PASS' if maximum<1e-7 else 'FAIL','max_absolute_error':maximum,'tolerance':1e-7,'parameters_checked':len(theta),'models_fitted':0,'seed':seed}


if __name__=='__main__':
    # Importing and derivative checking are allowed before a prefit freeze.
    print(json.dumps(gradient_check()))
